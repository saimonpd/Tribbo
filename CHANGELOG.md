# Cambios

## Sin publicar

### Fase 8: comprobación final
- Guía para probar todo Tribbo en el servidor de pruebas.

### Fase 7: puesta en marcha
- Guía para instalar Tribbo en una máquina virtual con Ubuntu Server.
- La web y el bot se encienden solos, con HTTPS en la red local.
- Copia de seguridad diaria, con 14 días de historial y pasos para recuperarla.

### Fase 6: panel
- Estadísticas de 7, 30 y 90 días: miembros, altas y bajas, cuánta gente se queda, sorteos, directos y avisos.
- Registro de auditoría en frases claras, con filtros por acción, origen, persona y fecha.

### Fase 5: directos
- Aviso en Discord al empezar un directo, con mención solo a quien activó los avisos.
- Si se corta y vuelve en menos de 30 minutos, no se avisa otra vez.
- El directo se ve en la portada y en su página. El reproductor de Twitch solo se carga si se pide.

### Fase 4: sorteos
- `/sorteo crear`, `sacar`, `repetir` y `cancelar` en Discord, para admins y moderadores.
- Participar y reclamar el premio con un botón. Los sorteos pueden ser solo para subs.
- El ganador sale solo al acabar el plazo, y el premio pasa a otra persona si no se reclama a tiempo.
- Gestión completa desde el panel y página pública de sorteos.

### Fase 3: el bot
- Bienvenida con mensaje y rol. Si entra mucha gente de golpe, un solo saludo para todos.
- Botón para activar o desactivar los avisos de directos.
- Registro de las acciones de moderación, sin el contenido de los mensajes.
- Ajustes en el panel: canales, rol y mensaje de bienvenida.

### Fase 2: base de datos, API y login
- Conexión cifrada con Supabase y migraciones que se pueden deshacer.
- Registro de auditoría, con borrado a los 90 días.
- Primera versión de la API, con una página que indica si todo responde (`/health`).
- Primera portada de la web, con el nombre Tribbo, su paleta y el canal de Twitch.
- Menú y pie de página en toda la web, con páginas de sorteos, directos y privacidad.
- Entrar y salir con Discord, solo para quien está en el servidor.
- Panel reservado a quien tiene el rol de admin.

### Fase 1: base del proyecto
- Dependencias, configuración de ejemplo y guía para crear las aplicaciones de Discord y Twitch.
- Comprobador de `.env`, que prueba las claves sin enseñarlas.
- Flujo de ramas y pull requests, con su plantilla.
- Configuración de Claude Code: normas, siete subagentes, hooks y las skills `frontend-design` y `supabase-postgres-best-practices`.
