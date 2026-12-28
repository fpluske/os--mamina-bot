FROM python:3.12-slim

# Bez cache pipu, menší image
ENV PIP_NO_CACHE_DIR=1

WORKDIR /app

# Nejdřív závislosti (doveze se cachnout), pak kód
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot.py .

# Data (usage.json) a config se-mountují jako volumes - viz docker-compose.yml.example
# (aby limitace přežily restart kontejneru)
VOLUME ["/app/data"]

CMD ["python", "bot.py"]