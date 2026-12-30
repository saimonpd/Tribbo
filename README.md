# Tribbo

Bot de Discord y web para la comunidad de un creador de contenido de Twitch: bienvenida, sorteos, avisos de directos, auditoría y panel de administración.

**Estado:** fase 1 de 8. Todavía no hay nada que ejecutar.

## Con qué está hecho

Python 3.13, discord.py, FastAPI, Jinja2, HTMX y Postgres en Supabase.

## Preparar el entorno

```bash
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
```

Para rellenar `.env`, sigue la [guía de Discord y Twitch](docs/crear-aplicaciones.md).

## Fases

1. Base del proyecto
2. Base de datos, API, login con Discord y permisos
3. Bot: bienvenida y auditoría
4. Sorteos en Discord y en la web, también para subs
5. Directos de Twitch, botón de avisos y portada
6. Panel de administración con KPIs
7. Puesta en marcha en el servidor y copias de seguridad
8. Comprobación final
