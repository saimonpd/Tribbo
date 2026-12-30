---
paths:
  - "tribbo/bot/**"
---
# Bot de Discord
- discord.py con comandos de barra. No uses APIs de Pycord ni de discord.js.
- Intents mínimos: los básicos y `members`. No pedimos `message_content` ni `presences`.
- Discord da 3 segundos para responder: usa `defer()` si hay que llamar a la API.
- Los botones deben sobrevivir a un reinicio: vistas con `timeout=None`, `custom_id` fijo y registro al arrancar.
- Respuestas personales (participar, activar avisos), siempre efímeras.
- `allowed_mentions` explícito en cada mensaje; solo el aviso de directo menciona un rol.
- Si la API no responde, el bot sigue vivo y avisa con un mensaje claro.
- Sincroniza los comandos en el servidor configurado y no en cada arranque.
