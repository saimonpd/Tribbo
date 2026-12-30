# Crear las aplicaciones de Discord y Twitch

Al terminar tendrás todas las claves que pide `.env.example`. Los menús de los dos portales están en inglés y sus nombres pueden variar un poco.

> **Las claves van solo en tu `.env`.** No las pegues en el chat de Claude, en Discord ni en GitHub. Si alguna se filtra, genera otra desde la misma página: la anterior deja de funcionar.

## Antes de empezar

1. En la carpeta del proyecto, crea tu archivo de claves:
   ```bash
   cp .env.example .env
   ```
2. Crea un **servidor de Discord de pruebas**. Lo usaremos hasta la puesta en marcha para no molestar a tu comunidad.
3. En Discord, activa **Ajustes de usuario → Avanzado → Modo desarrollador**. Sirve para copiar los ID con clic derecho.

## Discord

### 1. La aplicación
1. Entra en [discord.com/developers/applications](https://discord.com/developers/applications) y pulsa **New Application**. Llámala `Tribbo`.
2. En **OAuth2**, copia estos datos:
   - **Client ID** → `DISCORD_CLIENT_ID`
   - **Client Secret** (pulsa **Reset Secret**) → `DISCORD_CLIENT_SECRET`
3. En esa misma página, añade este **Redirect** y guarda:
   ```
   http://localhost:8000/auth/discord/callback
   ```

### 2. El bot
1. En **Bot**, pulsa **Reset Token** y copia el resultado → `DISCORD_BOT_TOKEN`. Solo se muestra una vez.
2. En **Privileged Gateway Intents**, activa solo **Server Members Intent**. Hace falta para la bienvenida y para contar altas y bajas.
3. Para que nadie más pueda invitar a tu bot, pon **Install Link** en **None** dentro de **Installation** y después desactiva **Public Bot** en **Bot**.

### 3. Invitarlo a tu servidor
1. En **OAuth2 → URL Generator**, marca `bot` y `applications.commands`.
2. Marca estos permisos y ninguno más. **No le des Administrador**:
   - View Channels
   - Send Messages
   - Embed Links
   - Read Message History
   - Manage Roles
   - View Audit Log
3. Abre el enlace generado y elige tu servidor de pruebas.

### 4. Roles y canales
1. Crea cuatro roles: administración, moderación (podrá gestionar sorteos desde Discord), avisos de directos y bienvenida, que el bot dará a la gente nueva.
2. En **Ajustes del servidor → Roles**, arrastra el rol del bot **por encima** de los roles de avisos y de bienvenida, para que pueda ponerlos y quitarlos, y **por debajo** de los de administración y moderación. Así, aunque alguien robara la clave del bot, no podría hacerse admin.
3. Solo en el canal de directos, da al bot el permiso **Mencionar @everyone, @here y todos los roles**. Así puede avisar al rol sin que cualquiera pueda mencionarlo.
4. Copia los ID con clic derecho:
   - Servidor → `DISCORD_GUILD_ID`
   - Rol de administración → `DISCORD_ADMIN_ROLE_ID`
   - Rol de moderación → `DISCORD_MOD_ROLE_ID`
   - Rol de avisos → `DISCORD_STREAM_ALERTS_ROLE_ID`

   El rol de bienvenida no va en `.env`: se elegirá desde la web.

### 5. Rol de subs
En tu servidor de verdad, la persona dueña del canal de Twitch lo conecta en **Ajustes de usuario → Conexiones** y luego activa **Ajustes del servidor → Integraciones → Twitch**. Discord crea solo el rol **Twitch Subscriber**.

En el servidor de pruebas basta con un rol normal que haga de sub. Copia su ID → `DISCORD_SUB_ROLE_ID`.

## Twitch

1. Activa la verificación en dos pasos en tu cuenta de Twitch: la piden para registrar aplicaciones.
2. Entra en [dev.twitch.tv/console/apps](https://dev.twitch.tv/console/apps) y pulsa **Register Your Application**.
3. Rellena el formulario:
   - **Name:** `Tribbo`. Si está cogido, añade algo detrás.
   - **OAuth Redirect URL:** `http://localhost:8000`. Es obligatoria, aunque no la usamos.
   - **Category:** Website Integration.
   - **Client Type:** Confidential.
4. Abre la aplicación con **Manage** y copia:
   - **Client ID** → `TWITCH_CLIENT_ID`
   - **New Secret** → `TWITCH_CLIENT_SECRET`
5. En `TWITCH_CHANNEL`, pon el nombre del canal tal como sale en `twitch.tv/NOMBRE`.

## Lo que queda

- **`DATABASE_URL`:** en Supabase, abre `tribo-dev`, pulsa **Connect** y copia la cadena **Session pooler**. Cambia el principio `postgresql://` por `postgresql+asyncpg://` y pon tu contraseña en lugar de `[YOUR-PASSWORD]`, sin dejar los corchetes. Si la contraseña tiene símbolos como `@`, `/` o `#`, lo más fácil es generar otra solo con letras y números.
- **`SESSION_SECRET` e `INTERNAL_API_TOKEN`:** ejecuta esto dos veces y usa un resultado distinto para cada una:
  ```bash
  python3.13 -c "import secrets; print(secrets.token_urlsafe(48))"
  ```

## Comprobar que todo funciona

Con `.venv` creado, protege el archivo y pruébalo. El comprobador no enseña ninguna clave ni cambia nada:
```bash
chmod 600 .env
.venv/bin/python scripts/check_env.py --online
```
