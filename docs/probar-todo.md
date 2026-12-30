# Probar Tribbo de principio a fin

Con el **servidor de Discord de pruebas**. Se tarda unos 30 minutos. Marca lo que vaya bien y apunta lo que no.

Para probar como una persona normal necesitas **otra cuenta de Discord**: la tuya sirve para las cosas de admin. Alguien de confianza puede echarte una mano.

## Preparar

- [ ] En `.env` están todas las claves. Compruébalo con:
  ```bash
  .venv/bin/python scripts/check_env.py --online
  ```
- [ ] Las tablas están al día: `.venv/bin/alembic upgrade head`
- [ ] En una terminal, la web:
  ```bash
  .venv/bin/uvicorn tribbo.api.app:create_app --factory --reload --no-access-log
  ```
- [ ] En otra, el bot. Debe decir «Bot conectado»:
  ```bash
  .venv/bin/python -m tribbo.bot --sync
  ```
- [ ] En Discord, crea tres canales: bienvenida, sorteos y directos. El bot tiene que poder ver, escribir e insertar enlaces en los tres. En el de directos necesita, además, el permiso para mencionar roles.

## La web

- [ ] <http://localhost:8000> se ve bien en el ordenador y con la ventana muy estrecha.
- [ ] Entras con Discord y te saluda por tu nombre.
- [ ] Con tu cuenta de admin aparece **Panel**. Con la otra cuenta, no, y `/admin` le dice que no puede entrar.
- [ ] **Salir** cierra la sesión.

## Ajustes

- [ ] En **Panel → Ajustes**, elige los tres canales, un rol de bienvenida y escribe el mensaje. Guarda y recarga: sigue ahí.
- [ ] Los roles de admin y moderación no salen en la lista de roles de bienvenida.

## Bienvenida y avisos

- [ ] Entra al servidor con la otra cuenta: a los 10 segundos sale el saludo con su nombre y tiene el rol.
- [ ] Pulsa **Activar/desactivar avisos**: responde solo a esa persona y le pone el rol. Otra vez, tras unos segundos, se lo quita.
- [ ] Apaga el bot con **Ctrl + C**, enciéndelo y vuelve a pulsar el botón del mensaje antiguo: sigue funcionando.

## Sorteos

- [ ] `/sorteo crear` con 5 minutos de duración: sale el mensaje en el canal de sorteos.
- [ ] La otra cuenta pulsa **Participar**. A los pocos segundos sube el contador. Si pulsa otra vez, le dice que ya está dentro.
- [ ] El sorteo sale en <http://localhost:8000/sorteos> y en el panel.
- [ ] `/sorteo sacar`: pide confirmación, sale el ganador y solo menciona a esa persona.
- [ ] Crea otro desde el panel, con 1 hora para reclamar. Al sacar ganador, el premio se reclama con el botón.
- [ ] Crea uno **solo para subs**: a quien no tenga el rol de sub no le deja participar.
- [ ] Crea uno de 1 minuto y espera: el ganador sale solo.
- [ ] La otra cuenta no puede usar `/sorteo`.

## Directos

- [ ] Empieza un directo en Twitch. En un minuto, más o menos, sale el aviso en el canal de directos. Suena a quien tiene los avisos activados y a nadie más.
- [ ] En la portada aparece **En directo ahora** y el reproductor se abre al pulsar el botón.
- [ ] Corta el directo y vuelve antes de 30 minutos: no avisa otra vez.

Tribbo no avisa si se enciende cuando el directo lleva ya más de una hora.

## Panel

- [ ] **Estadísticas** enseña los miembros de ahora. La gráfica sale a partir del segundo día.
- [ ] Aísla un momento a la otra cuenta y quítaselo. En **Auditoría** salen las dos cosas, con quién y a quién.
- [ ] En **Auditoría**, filtra por **Sorteos** y por fechas.

## Si algo falla

Mira la terminal donde pasó: la de la web o la del bot. Copia el error, pero **nunca tu `.env`** ni direcciones con `code=`.
