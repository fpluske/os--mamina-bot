"""
Discord Voice-Limit Bot
-----------------------
Sleduje vybrané user ID a hlídá, kolik času stráví na voice kanálech.
Když user překročí denní limit (výchozí 60 minut / den), bot ho odpojí
z voice a už se nemůže připojit, dokud nepřijde nový den (reset v 00:00 UTC).

Požadavky:
- discord.py 2.x  (pip install discord.py)
- V Discord Developer Portal zapni "Privileged Gateway Intents":
    * SERVER MEMBERS INTENT
    * voice state update (součástí members intentu nestačí - zapni i tato)
- Bot potřebuje oprávnění "Move Members" (a "Manage Channels", pokud
  chceš mazat zprávy v kanálech).
"""

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord.ext import commands, tasks

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.json"
USAGE_FILE = BASE_DIR / "data" / "usage.json"


def load_config():
    """
    Konfigurace: primárně z proměnných prostředí (Docker / .env),
    záloha config.json pro lokální spuštění bez Dockeru.
    """
    token = os.environ.get("DISCORD_TOKEN")
    if token:
        ids_raw = os.environ.get("WATCHED_USER_IDS", "")
        ids = [int(x.strip()) for x in ids_raw.split(",") if x.strip()]
        if not ids:
            raise SystemExit("Chybí WATCHED_USER_IDS v .env (čárkou oddělená ID).")
        channel = os.environ.get("DISCONNECT_CHANNEL_ID", "").strip()
        return {
            "token": token,
            "watched_user_ids": ids,
            "daily_limit_minutes": float(os.environ.get("DAILY_LIMIT_MINUTES", "60")),
            "disconnect_channel_id": int(channel) if channel else None,
        }
    if CONFIG_FILE.exists():
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    raise SystemExit(
        "Chybí konfigurace! Buď vytvoř config.json (viz config.example.json), "
        "nebo doplň .env (DISCORD_TOKEN, WATCHED_USER_IDS)."
    )


cfg = load_config()
TOKEN = cfg["token"]
WATCHED_IDS = {int(x) for x in cfg["watched_user_ids"]}
# Limit v minutách; starý klíč daily_limit_hours se stále podporuje (×60)
LIMIT_SECONDS = float(cfg.get("daily_limit_minutes",
                              float(cfg.get("daily_limit_hours", 1.0)) * 60)) * 60
DISCONNECT_CHANNEL_ID = cfg.get("disconnect_channel_id")  # nepovinné


def today_key():
    """Dnešní datum jako klíč (UTC) - mění se v 00:00 UTC."""
    return datetime.now(timezone.utc).date().isoformat()


class UsageStore:
    """
    Ukládá denní spotřebu voice času pro každé sledované ID.
    Struktura v usage.json:
      {"<user_id>": {"date": "2026-12-28", "seconds": 123.0, "session_start": 1714...}}
    - date:   den, ke kterému čísla patří (jinak se resetuje)
    - seconds: už sečtený čas z předchozích relací
    - session_start: čas začátku právě běžící relace, nebo None
    """

    def __init__(self):
        self.data = {}
        self._load()

    def _load(self):
        if USAGE_FILE.exists():
            try:
                self.data = json.loads(USAGE_FILE.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                self.data = {}

    def _save(self):
        USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = USAGE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        tmp.replace(USAGE_FILE)

    def _rec(self, uid: int):
        """Získá záznam pro uid; pokud je z předchozího dne, resetuje ho."""
        rec = self.data.get(str(uid))
        if rec is None or rec["date"] != today_key():
            rec = {"date": today_key(), "seconds": 0.0, "session_start": None}
            self.data[str(uid)] = rec
            self._save()
        return rec

    def elapsed(self, uid: int) -> float:
        """Kolik sekund strávil uid na voice dnes (vč. běžící relace)."""
        rec = self._rec(uid)
        total = rec["seconds"]
        if rec["session_start"] is not None:
            total += time.time() - rec["session_start"]
        return total

    def blocked(self, uid: int) -> bool:
        """Platí pro uid už denní limit?"""
        return self.elapsed(uid) >= LIMIT_SECONDS

    def session_start(self, uid: int):
        rec = self._rec(uid)
        rec["session_start"] = time.time()
        self._save()

    def session_end(self, uid: int):
        rec = self._rec(uid)
        if rec["session_start"] is not None:
            rec["seconds"] += time.time() - rec["session_start"]
            rec["session_start"] = None
            self._save()


store = UsageStore()


class VoiceLimitBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True        # vyžadováno pro voice_state_update s memberem
        super().__init__(command_prefix="!", intents=intents, help_command=None)

    async def on_ready(self):
        print(f"[OK] Bot připojen jako {self.user} (id={self.user.id})")
        print(f"[OK] Sledované ID: {sorted(WATCHED_IDS)}")
        print(f"[OK] Denní limit: {LIMIT_SECONDS / 60:.1f} min (reset {today_key()} -> next day UTC)")
        self.limit_watchdog.start()

    # ------------------------------------------------------------------
    # Hlavní logika: sledování voice stavů
    # ------------------------------------------------------------------
    async def on_voice_state_update(self, member: discord.Member,
                                    before: discord.VoiceState,
                                    after: discord.VoiceState):
        if member.bot or member.id not in WATCHED_IDS:
            return

        # 1) Uživatel se připojuje (nebo přesouvá mezi kanály)
        if after.channel is not None and (before.channel is None or before.channel != after.channel):
            if store.blocked(member.id):
                await self.force_disconnect(member,
                                            "🚫 Vyčerpal jsi denní limit na voice! "
                                            f"Limit: {LIMIT_SECONDS/60:.0f} min/den. "
                                            "Zkus to znovu až nový den (reset v 00:00 UTC).")
                return
            # Přesun mezi kanály: nejdřív ukončit starou relaci, pak začít novou
            if before.channel is not None:
                store.session_end(member.id)
            store.session_start(member.id)
            used_min = store.elapsed(member.id) / 60
            await self.notify(member,
                              f"ℹ️ Voice limit: nyní {used_min:.1f} min / {LIMIT_SECONDS/60:.0f} min denně.")
            return

        # 2) Uživatel ODPOJUJE z voice -> zapíšeme elapsed čas
        if before.channel is not None and after.channel is None:
            store.session_end(member.id)
            # Jestli už limit platí, pošleme info (připojení teď neřešíme)
            if store.blocked(member.id):
                await self.notify(member,
                                  "⚠️ Denní voice limit byl překročen. "
                                  "Další připojení bude blokované do konce dne (UTC). https://klipy.com/gifs/im-out-on-the-porch-fexsh")
            return


    # ------------------------------------------------------------------
    # Pomocné metody
    # ------------------------------------------------------------------
    async def force_disconnect(self, member: discord.Member, reason: str):
        """
        Odpojí člena z voice kanálu. Správná metoda v discord.py 2.x je
        member.move_to(channel) - s None člena odpojí z voice ("kick").
        Pokud je v configu nastavený disconnect_channel_id, přesuneme
        člena tam, jinak move_to(None) = přímé odpojení.
        """
        guild = member.guild
        ch = guild.get_channel(DISCONNECT_CHANNEL_ID) if DISCONNECT_CHANNEL_ID else None
        try:
            if ch is not None:
                await member.move_to(ch)
            else:
                await member.move_to(None)  # kick z voice (discord.py >= 1.1)
        except discord.Forbidden:
            print(f"[WARN] Nemám oprávnění Move Members pro {member} - zkus oprávnění.")
        except Exception as e:
            print(f"[ERR] force_disconnect selhal: {e}")
        await self.notify(member, reason)

    async def notify(self, member: discord.Member, text: str):
        """Zkusí DM, fallback na reply v kanálu."""
        try:
            await member.send(text)
        except discord.Forbidden:
            print(f"[INFO] DM zablokováno pro {member} - zprávy se nedodaly.")

    # ------------------------------------------------------------------
    # Watchdog: každých 30 s zkontroluje, zda sledovaný uživatel už
    # vyčerpal limit, případně ho odpojí (pojištění, pokud by event
    # kvůli restartu nebo výpadku unikl).
    # Používá veřejné API (cached members + member.voice), ne privátní
    # atributy - guild.voice_states v discord.py 2.x neexistuje!
    # ------------------------------------------------------------------
    @tasks.loop(seconds=30)
    async def limit_watchdog(self):
        await self._check_watchdog()

    async def _check_watchdog(self):
        """Kontrolní logika watchdogu (oddělená od loopu, aby šla testovat)."""
        try:
            for guild in self.guilds:
                # members jsou cached (intents.members = True)
                for member in guild.members:
                    if member.bot or member.id not in WATCHED_IDS:
                        continue
                    if member.voice is not None and store.blocked(member.id):
                        await self.force_disconnect(member,
                            "⏰ Vyčerpal jsi denní voice limit.")
        except Exception as e:
            # watchdog nesmí shodit bota - jen logged a pokračuje
            print(f"[ERR] limit_watchdog selhal: {e}")

    @limit_watchdog.before_loop
    async def before_watchdog(self):
        await self.wait_until_ready()


if __name__ == "__main__":
    bot = VoiceLimitBot()
    bot.run(TOKEN)
