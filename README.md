# Tribbo

Bot de Discord y web para la comunidad de un creador de contenido de Twitch: bienvenida, sorteos, avisos de directos, auditoría y panel de administración.

**Estado:** fase 2 de 8. La web arranca y se puede entrar con Discord; aún no hay bot ni sorteos.

## Con qué está hecho

Python 3.13, discord.py, FastAPI, Jinja2, HTMX y Postgres en Supabase.

## Preparar el entorno

```bash
python3.13 -m venv .venv
.venv/bin/pip install --uploaded-prior-to P14D -r requirements.txt
cp .env.example .env
```

Para rellenar `.env`, sigue la [guía de Discord y Twitch](docs/crear-aplicaciones.md).

## Arrancar la web

```bash
.venv/bin/alembic upgrade head
.venv/bin/uvicorn tribbo.api.app:create_app --factory --reload --no-access-log
```

Abre <http://localhost:8000>. Para comprobar la base de datos, <http://localhost:8000/health> debe mostrar `{"status":"ok","database":"ok"}`.

## Fases

1. Base del proyecto
2. Base de datos, API, login con Discord y permisos
3. Bot: bienvenida y auditoría
4. Sorteos en Discord y en la web, también para subs
5. Directos de Twitch, botón de avisos y portada
6. Panel de administración con KPIs
7. Puesta en marcha en el servidor y copias de seguridad
8. Comprobación final
