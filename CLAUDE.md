# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Tribbo es un bot de Discord y una web para la comunidad de un creador de contenido de Twitch. Un solo servidor de Discord y un solo canal. Habla con la persona en español.

**Estado:** las 8 fases están hechas. Falta que la persona lo pruebe (`docs/probar-todo.md`) y lo instale (`docs/puesta-en-marcha.md`). Las fases están en `README.md`. Actualiza esta línea en cada pull request.

## Normas de la persona
- **No instalar nada en el portátil.** Las dependencias se añaden a `requirements.txt` con versión fija y solo se instalan dentro de `.venv`. Pregunta antes de ejecutar `pip`.
- **`.env` no se lee ni se edita.** Las variables nuevas van en `.env.example`, y se avisa a la persona para que las rellene.
- **A `main` solo se llega con un pull request que acepta la persona.** El repositorio es público: ni claves, ni correos, ni IPs, ni datos de la comunidad.

## Comandos
```bash
python3.13 -m venv .venv                          # crear el entorno
.venv/bin/pip install --uploaded-prior-to P14D -r requirements.txt   # dependencias con más de 14 días
.venv/bin/uvicorn tribbo.api.app:create_app --factory --reload --no-access-log   # API en localhost:8000
.venv/bin/python -m tribbo.bot                    # bot; añade --sync si cambian los comandos
.venv/bin/python -m pytest                        # tests rápidos, sin red
.venv/bin/python -m pytest -m supabase            # tests contra la base de datos de desarrollo
.venv/bin/python -m pytest tests/test_x.py::test_y   # un solo test
.venv/bin/alembic revision --autogenerate -m "que cambia"   # nueva migración; revísala a mano
.venv/bin/alembic upgrade head                    # aplicar migraciones
.venv/bin/ruff format . && .venv/bin/ruff check --fix .
python3.13 -m unittest tests/test_hooks.py             # tests de los hooks, sin .venv
.venv/bin/python scripts/check_env.py --online    # revisa .env sin enseñar valores
```

## Arquitectura
Dos procesos que comparten repositorio:
- **API y web** (`tribbo/api`, `tribbo/web`): FastAPI, Jinja2 y HTMX. Es la única que accede a la base de datos.
- **Bot** (`tribbo/bot`): discord.py. No toca la base de datos; llama a `/internal` (`tribbo/api/internal.py`) con `INTERNAL_API_TOKEN`. Cada función es un cog que se añade en `setup_hook`.
- **`tribbo/core`**: modelos y reglas de negocio, sin depender de Discord ni de HTTP. Un sorteo se comporta igual desde el botón de Discord que desde la web porque ambos pasan por aquí.

Decisiones que afectan a varias partes:
- **De la web al bot:** la API guarda tareas en `bot_tasks`, en la misma transacción que el cambio, y el bot las recoge cada 3 segundos (`tribbo/bot/tasks.py`). Así no se pierden si está apagado. Caducan al día.
- **Sorteos:** las reglas están en `tribbo/core/raffles.py`. `RaffleService` (`tribbo/api/raffles.py`) saca los ganadores, a mano o a su hora, y comprueba los requisitos en Discord otra vez.
- **Ajustes:** una sola fila en `server_settings`, que se edita en `/admin/ajustes`. El bot la pide a la API y la recuerda 30 segundos.
- **Sesión:** la cookie, firmada, solo guarda el ID de Discord y el token CSRF. El nombre y los roles se piden a Discord con el token del bot y se recuerdan 30 segundos. La sesión caduca a los 7 días de entrar.
- **Permisos:** se comprueban en la API en cada petición, según los roles de Discord (`Admin` y `CurrentMember` en `tribbo/api/auth.py`). Toda acción por POST lleva `verify_csrf`. Ocultar un botón no es un permiso.
- **Base de datos:** Postgres en Supabase, en el esquema privado `tribbo` y no en `public`, que Supabase expone en su API. El esquema cambia solo con migraciones de Alembic. El MCP de Supabase es de lectura y apunta a desarrollo.
- **Twitch:** `watch` (`tribbo/api/twitch.py`) consulta su API cada minuto y `tribbo/core/streams.py` decide si toca avisar. Se hace así porque los webhooks exigen HTTPS público y la web solo está en la red local. Quién es sub se sabe por el rol que da la integración de Twitch con Discord.
- **Producción:** máquina virtual con Ubuntu Server en Proxmox, con dos servicios de systemd, HTTPS local de Caddy y copias diarias (`deploy/`, `scripts/backup.py`, `docs/puesta-en-marcha.md`). Nunca por HTTP fuera de `localhost`: se podría copiar la cookie de un admin.
- **Dependencias:** `requirements.txt` son las que elegimos; `requirements.lock`, las versiones exactas de todas, para el servidor. Si cambia una, se rehace el otro.

## Cuando algo falle
- Busca la causa real antes de tocar nada, y arregla eso, no el síntoma.
- No tapes el error: nada de borrar o saltarse tests, silenciar excepciones ni desactivar hooks o reglas de `ruff` para que pase.
- Después de arreglarlo, repite lo que fallaba y lanza los tests para confirmar que funciona y que no se ha roto otra cosa.
- Revisa tu propio cambio: que sea la solución adecuada, lo más simple posible y sin problemas de seguridad.
- Si el error puede repetirse, añade un test que lo cubra.
- Si tras dos intentos sigue fallando, o la solución cambia el plan, para y explica qué pasa y qué opciones hay.
- Cuenta siempre qué falló, por qué y cómo se ha resuelto.

## Ramas y pull requests
- `main` siempre funciona. Nadie hace commits ni push directos.
- Una rama por pieza que se pueda revisar de una vez, no una por fase entera: `fase-2-base-de-datos`, `fase-2-login`. Arreglos sueltos: `arreglo-nombre-corto`.
- Cada rama sale de `main` actualizado. Excepción acordada para las fases 3 a 8: cada una sale de la anterior, porque la persona las revisa todas al final.
- Cada rama acaba en un pull request con la plantilla de `.github/`. Los cambios que pida la persona van a la misma rama.
- Lo acepta la persona con "Squash and merge". Las ramas encadenadas se aceptan en orden y con "Create a merge commit": con squash, la siguiente daría conflictos. Después se borra la rama y se actualiza `main` en local.

## Al cerrar cada pull request
1. `tests`: cubre lo nuevo y ejecuta la batería completa.
2. `revisor-codigo` y `seguridad`; si cambia la interfaz, también `accesibilidad`; si cambian textos visibles, `textos`.
3. `creador-contenido`, solo en el último de cada fase: ideas de mejora. Se proponen a la persona, no se implementan sin su visto bueno.
4. Corrige los problemas reales y resume a la persona lo que se descarta.
5. `git`: commits, `CHANGELOG.md`, subida de la rama y texto del pull request. Nunca con hallazgos graves de `seguridad` abiertos.

No los lances en cada edición: gastan mucho.
