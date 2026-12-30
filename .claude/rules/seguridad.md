---
paths:
  - "tribbo/**"
  - "migrations/**"
  - "requirements.txt"
  - ".env.example"
---
# Seguridad
- OAuth de Discord con `state` y solo el permiso `identify`.
- Cookies de sesión `HttpOnly` y `SameSite=Lax`; `Secure` siempre que haya HTTPS. Token CSRF en toda acción que modifique datos.
- La API comprueba el rol en cada petición. El rol nunca viene del navegador.
- El token interno se compara con `secrets.compare_digest`.
- Los ganadores se eligen con `secrets`, no con `random`. Cada tirada queda registrada y no se puede editar.
- Todo cambio hecho por un admin se apunta en la auditoría: quién, qué y cuándo.
- No se guarda el contenido de los mensajes, ni correos, ni IPs. Ni claves ni tokens en los logs: uvicorn va con `--no-access-log`, porque apunta IPs y códigos de login.
- Nombres de usuario y textos de sorteos son datos ajenos: siempre escapados, sin `|safe`.
- Dependencias con versión fija y al menos 14 días publicada, por si una versión sale con código malicioso. Se instalan con `--uploaded-prior-to P14D`, que también filtra las indirectas. Excepción: parches de seguridad.
