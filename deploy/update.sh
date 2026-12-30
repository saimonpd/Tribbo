#!/usr/bin/env bash
# Actualiza Tribbo a lo último de main. Se instala en /usr/local/sbin, donde solo escribe root:
# si se lanzara con sudo desde /opt/tribbo, quien entrara como «tribbo» podría cambiarlo.
#   sudo tribbo-update
set -euo pipefail
cd /opt/tribbo

as_tribbo() { sudo -u tribbo -H "$@"; }

echo "Copia de seguridad antes de tocar nada…"
systemctl start tribbo-backup.service

before=$(as_tribbo git rev-parse HEAD)
as_tribbo git pull --ff-only
as_tribbo .venv/bin/pip install --quiet -r requirements.lock

# Con la web y el bot parados, para que nadie use tablas a medio cambiar.
systemctl stop tribbo-bot tribbo-api
if ! as_tribbo .venv/bin/alembic upgrade head; then
  # No se enciende solo: el código ya es el nuevo y las tablas no.
  echo "Han fallado los cambios en las tablas y Tribbo SIGUE PARADO." >&2
  echo "La copia de antes está en /var/backups/tribbo. Mira la guía: «Recuperar una copia»." >&2
  exit 1
fi
systemctl start tribbo-api tribbo-bot

if ! as_tribbo git diff --quiet "$before" HEAD -- deploy; then
  echo "AVISO: han cambiado archivos de deploy/. Revísalos y aplícalos: apartado «Día a día» de la guía."
fi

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
