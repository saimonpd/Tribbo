# Poner Tribbo en marcha en el servidor

Guía para una máquina virtual nueva con **Ubuntu Server** en Proxmox. Al acabar, la web y el bot se encienden solos, la web va con HTTPS en tu red y hay una copia de seguridad cada día.

> Haz antes las pruebas en tu portátil con el servidor de Discord de pruebas. Aquí se usa el servidor de verdad.

## 1. La máquina virtual

En Proxmox: 2 núcleos, 2 GB de memoria y 20 GB de disco sobran. Ponle una **IP fija**, porque la necesitarás en el paso 6.

## 2. Programas

Entra en la máquina y ejecuta:
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y git curl ca-certificates nano ufw software-properties-common postgresql-common
sudo timedatectl set-timezone Europe/Madrid
```

**Python 3.13**, el mismo que en tu portátil. Ubuntu suele traer otra versión, así que se instala aparte, desde el repositorio [deadsnakes](https://launchpad.net/~deadsnakes/+archive/ubuntu/ppa):
```bash
sudo add-apt-repository -y ppa:deadsnakes/ppa
sudo apt install -y python3.13 python3.13-venv
```

**`pg_dump` 17**, para las copias. Debe ser de la versión de tu base de datos o más nuevo:
```bash
sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
sudo apt install -y postgresql-client-17
pg_dump --version
```

**Caddy**, que pone el HTTPS. Sigue los pasos para Ubuntu de [su página](https://caddyserver.com/docs/install#debian-ubuntu-raspbian).

## 3. Tribbo

```bash
sudo useradd --system --home-dir /opt/tribbo --shell /usr/sbin/nologin tribbo
sudo install -d -o tribbo -g tribbo -m 755 /opt/tribbo
sudo install -d -o tribbo -g tribbo -m 700 /var/backups/tribbo
cd /opt/tribbo
sudo -u tribbo git clone https://github.com/saimonpd/Tribbo.git .
sudo -u tribbo python3.13 -m venv .venv
sudo -u tribbo .venv/bin/pip install -r requirements.lock
```

## 4. Las claves de producción

Crea **otra aplicación de Discord** para el servidor de verdad, siguiendo la [guía de Discord y Twitch](crear-aplicaciones.md). Así las pruebas de tu portátil no se mezclan con la comunidad. La de Twitch puede ser la misma.

```bash
sudo -u tribbo cp .env.example .env
sudo -u tribbo chmod 600 .env
sudo -u tribbo nano .env
```

Cambia respecto a tu portátil:

- `ENVIRONMENT=production`
- `DISCORD_REDIRECT_URI=https://tribbo.home.arpa/auth/discord/callback`. Añade esa misma dirección en **Redirects**, en el portal de Discord.
- Los ID del servidor y de los roles de verdad. En `DISCORD_SUB_ROLE_ID`, el rol que crea la integración de Twitch.
- `DATABASE_URL`: la cadena **Session pooler** del proyecto `tribo-prod`.
- `SESSION_SECRET` e `INTERNAL_API_TOKEN`: genera unas nuevas, no copies las del portátil.
- `API_BASE_URL` se queda en `http://localhost:8000`.

Compruébalo todo y crea las tablas:
```bash
sudo -u tribbo .venv/bin/python scripts/check_env.py --online
sudo -u tribbo .venv/bin/alembic upgrade head
```

Registra los comandos del bot. Cuando salga «Bot conectado», páralo con **Ctrl + C**:
```bash
sudo -u tribbo .venv/bin/python -m tribbo.bot --sync
```

## 5. Que se encienda solo

```bash
sudo install -m 644 deploy/*.service deploy/*.timer /etc/systemd/system/
sudo install -m 755 deploy/update.sh /usr/local/sbin/tribbo-update
sudo systemctl daemon-reload
sudo systemctl enable --now tribbo-api tribbo-bot tribbo-backup.timer
curl --silent --retry 10 --retry-connrefused http://127.0.0.1:8000/health
systemctl status --no-pager tribbo-api tribbo-bot
```

## 6. HTTPS en tu red

```bash
sudo install -m 644 deploy/Caddyfile /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

`home.arpa` es un nombre reservado para redes de casa, así que no hace falta comprar nada. En cada equipo que vaya a entrar:

1. **Que sepa dónde está.** Lo más cómodo es añadir `tribbo.home.arpa` con la IP de la máquina en el DNS de tu router. Si no te deja, en un Mac o Linux añade esta línea a `/etc/hosts`, con la IP de tu máquina:
   ```
   IP-DE-LA-MAQUINA tribbo.home.arpa
   ```
2. **Que se fíe del certificado.** Copia el certificado raíz de Caddy desde la máquina:
   ```bash
   sudo cat /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt
   ```
   Guárdalo como `tribbo-raiz.crt` en tu equipo. En Mac, ábrelo con **Acceso a Llaveros** y márcalo como **Confiar siempre**. Instálalo solo en equipos tuyos: quien controle la máquina virtual podría crear certificados válidos para ellos.

Abre <https://tribbo.home.arpa>, entra con Discord y mira el panel.

**No abras puertos de tu router hacia esta máquina.** Tribbo está pensado para tu red.

Pon un cortafuegos que solo deje entrar desde tu red. Cambia `TU-RED/24` por la tuya; la ves con `ip route`. **Escribe bien la primera línea o te quedarás sin SSH**; si pasa, entra por la consola de Proxmox:
```bash
sudo ufw allow from TU-RED/24 to any port 22 proto tcp
sudo ufw allow from TU-RED/24 to any port 80,443 proto tcp
sudo ufw enable
```

## 7. Copias de seguridad

Se hacen cada día a las 5:00 en `/var/backups/tribbo` y se guardan 14 días. Prueba la primera ahora:
```bash
sudo systemctl start tribbo-backup.service
sudo ls -lh /var/backups/tribbo
```

Están en la misma máquina que Tribbo. Añade la máquina virtual a las copias de Proxmox, a ser posible en otro disco. Esas copias incluyen tus claves y datos de la comunidad. Las normales de Proxmox no se cifran: guárdalas en un disco cifrado, o usa Proxmox Backup Server, que sí puede. Borra las antiguas.

**Recuperar una copia.** Las tablas actuales no se borran: se apartan, por si algo sale mal.

1. Para Tribbo y elige la copia:
   ```bash
   sudo systemctl stop tribbo-api tribbo-bot
   sudo ls /var/backups/tribbo
   ```
2. En Supabase, abre el **SQL Editor** de `tribo-prod` y aparta las tablas actuales:
   ```sql
   alter schema tribbo rename to tribbo_anterior;
   ```
3. Restaura la copia. El usuario y el servidor están en tu cadena de Supabase; la contraseña te la pide, no la escribas en la orden:
   ```bash
   cd /opt/tribbo
   sudo -u tribbo pg_restore --single-transaction --exit-on-error --no-owner --no-privileges \
     --dbname "postgresql://USUARIO@SERVIDOR:5432/postgres?sslmode=verify-full&sslrootcert=/opt/tribbo/certs/supabase-ca-2021.crt" \
     /var/backups/tribbo/NOMBRE-DE-LA-COPIA.dump
   ```
4. Pon las tablas al día y enciende Tribbo:
   ```bash
   sudo -u tribbo .venv/bin/alembic upgrade head
   sudo systemctl start tribbo-api tribbo-bot
   ```
5. Cuando compruebes que todo está bien, borra las tablas apartadas, que tienen datos de la comunidad:
   ```sql
   drop schema tribbo_anterior cascade;
   ```

Prueba una vez la recuperación en `tribo-dev` antes de necesitarla de verdad.

## Día a día

- **Actualizar** a lo último de `main`, con copia de seguridad previa: `sudo tribbo-update`. Si avisa de que han cambiado los archivos de `deploy/`, míralos y aplícalos:
  ```bash
  cd /opt/tribbo
  sudo install -m 644 deploy/*.service deploy/*.timer /etc/systemd/system/
  sudo install -m 755 deploy/update.sh /usr/local/sbin/tribbo-update
  sudo install -m 644 deploy/Caddyfile /etc/caddy/Caddyfile
  sudo systemctl daemon-reload
  sudo systemctl restart tribbo-api tribbo-bot
  sudo systemctl reload caddy
  ```
- **Ver qué pasa:** `journalctl -u tribbo-bot -n 50` o `journalctl -u tribbo-api -n 50`
- **Reiniciar:** `sudo systemctl restart tribbo-api tribbo-bot`
- **Si cambian los comandos de Discord:**
  ```bash
  sudo systemctl stop tribbo-bot
  cd /opt/tribbo && sudo -u tribbo .venv/bin/python -m tribbo.bot --sync
  sudo systemctl start tribbo-bot
  ```
- **Cerrar todas las sesiones de la web:** cambia `SESSION_SECRET` en `.env` y reinicia `tribbo-api`.
