FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CONFIG_FILE=/data/config.json

# Install runtime dependencies.
COPY agent/requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

# Copy the agent runtime as a single immutable image layer.
COPY agent/bot.py agent/agent_client.py agent/chat_relay.py agent/wings_console.py agent/i18n.py ./
COPY agent/adapters ./adapters
COPY agent/handlers ./handlers
COPY agent/components ./components
COPY agent/utils ./utils

# Keep legacy-mode state on a persistent volume.
RUN mkdir -p /data && chmod 777 /data

HEALTHCHECK --interval=60s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "from pathlib import Path; import os,sys,time; p=Path(os.getenv('HEALTH_FILE', '/tmp/ptero-bot-health')); sys.exit(0 if p.exists() and time.time()-p.stat().st_mtime < 90 else 1)"

STOPSIGNAL SIGTERM

CMD ["python", "bot.py"]
