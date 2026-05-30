FROM python:3.9-slim

WORKDIR /app

# Install dependencies
COPY app/backend/requirements-railway.txt .
RUN pip install --upgrade pip && pip install --no-cache-dir -r requirements-railway.txt

# Copy server + domain modules
COPY app/backend/14-APP-server.py .
COPY app/backend/domain/ domain/

# ClickUp Mirror modules (PRs #714-#724 — épico E0)
# 14-APP-server.py importa clickup_bootstrap no topo → sem esses arquivos
# o boot do servidor falha com ModuleNotFoundError e Railway marca
# Healthcheck failure (deploy do PR #725 quebrou por isso).
COPY app/backend/clickup_client.py .
COPY app/backend/clickup_apply.py .
COPY app/backend/clickup_bootstrap.py .
# E1 webhook + E3 reconcile (PR #769) — sem esses 3 o handler do webhook faz
# `from clickup_webhook import ...` e quebra com ModuleNotFoundError (502).
COPY app/backend/clickup_admin.py .
COPY app/backend/clickup_webhook.py .
COPY app/backend/clickup_reconcile.py .
COPY app/backend/clickup_mirror_read.py .

# Copy AI patterns and evaluation scripts
COPY ai/patterns/ ai/patterns/
COPY ai/ragas/ ai/ragas/

# Environment variables (overridden at runtime via .env or docker-compose)
ENV PORT=9999

EXPOSE 9999

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://localhost:9999/api/health', timeout=5)" || exit 1

CMD ["python3", "14-APP-server.py"]
