# Voice-Limit Bot

Discord bot, který sleduje vybrané **user ID** a hlídá čas strávený na voice
kanálech. Když user překročí **denní limit** (výchozí 1 hodina), bot ho
**odpojí** z voice a další připojení blokuje **do konce dne** (reset v 00:00 UTC).

## Jak to funguje

1. `on_voice_state_update` sleduje, kdy sledovaný user vstoupí/opustí voice kanál.
2. Čas v kanálu se počítá a ukládá do `data/usage.json` (přežije restart bota).
3. Když user vstoupí do voice a už má dnes limit vyčerpaný → bot ho **okamžitě
   odpojí** (`member.move(None)`) a pošle mu DM vysvětlení.
4. Když user během sezení překročí limit → watchdog (každých 30 s) ho odpojí.
5. Nový den (00:00 UTC) → záznam se dení automaticky resetuje a user se může
   připojit znovu.

## Nastavení

1. V [Discord Developer Portal](https://discord.com/developers/applications)
   vytvoř aplikaci/bota a **zapni Privileged Intents**:
   - **SERVER MEMBERS INTENT** (nutné pro `voice_state_update` s memberem)
2. Pozvi bota na server s oprávněními: **Move Members** (a Ideally i Send Messages).
3. Zkopíruj konfiguraci a doplň hodnoty:

```bash
cp config.example.json config.json
```

```json
{
  "token": "TVŮJ_TOKEN",
  "watched_user_ids": [123456789012345678],
  "daily_limit_hours": 1,
  "disconnect_channel_id": null
}
```

- `watched_user_ids` – ID userů, které bot hlídá (lze jich přidat více)
- `daily_limit_hours` – denní limit v hodinách (výchozí 1)
- `disconnect_channel_id` – nepovinné; pokud bot nemá oprávnění odpojit
  přes `move(None)`, může člena přesunout do tohoto kanálu

## Spuštění

```bash
pip install -r requirements.txt
python bot.py
```

## Poznámky / limity

- Discord API **neumožňuje úplně zakázat** připojení do voice – nejbližší
  ekvivalent "boku" bota je okamžité odpojení při každém pokusu o připojení.
  User tedy může zkusit připojit, ale bot ho okamžitě vytáhne ven.
- Reset dne probíhá v **00:00 UTC** (v ČR je to tedy 1:00–2:00 ráno SEČ).
- Čas se počítá pouze tehdy, když je user připojený k voice kanálu.
- Stav se ukládá do `data/usage.json` – při ručním smazání se limity resetuj.