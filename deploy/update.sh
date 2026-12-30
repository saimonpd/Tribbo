#!/usr/bin/env bash
# Actualiza Tribbo a lo último de main. Se lanza en la máquina virtual con:
#   sudo /opt/tribbo/deploy/update.sh
set -euo pipefail
cd /opt/tribbo

as_tribbo() { sudo -u tribbo -H "$@"; }

echo "Copia de seguridad antes de tocar nada…"
systemctl start tribbo-backup.service

as_tribbo git pull --ff-only
as_tribbo .venv/bin/pip install --quiet -r requirements.lock
as_tribbo .venv/bin/alembic upgrade head

install -m 644 deploy/*.service deploy/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl restart tribbo-api tribbo-bot

echo "Comprobando que responde…"
for _ in {1..20}; do
  if curl --silent --fail --output /dev/null http://127.0.0.1:8000/health; then
    echo "Tribbo está actualizado y en marcha."
    exit 0
  fi
  sleep 1
done
echo "La web no responde. Mira qué pasa con: journalctl -u tribbo-api -n 50" >&2
exit 1
