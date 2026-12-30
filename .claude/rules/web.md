---
paths:
  - "tribbo/web/**"
  - "**/*.html"
  - "**/*.css"
---
# Web
- Antes de crear o rediseñar una pantalla, usa la skill `frontend-design`.
- HTML del servidor con Jinja2. HTMX para interacciones, servido desde el proyecto y no desde un CDN.
- Marca: "Tribbo" en texto hace de logo.
- Paleta, como variables CSS `--color-*`:
  50 `#ECF7F9`, 100 `#C9E8ED`, 200 `#A7D9E2`, 300 `#85CAD6`, 400 `#62BBCB`, 500 `#40ACBF`, 600 `#308391`, 700 `#296E7A`, 800 `#1D4F58`, 900 `#123036`, 950 `#061113`.
- Contraste: texto blanco solo sobre 700 o más oscuro. Sobre 500, texto 950. El 600 con blanco no llega a WCAG AA.
- WCAG 2.2 AA: todo usable con teclado, foco visible, etiquetas en formularios y `prefers-reduced-motion`.
- Los cambios que hace HTMX se anuncian con `aria-live` cuando importan.
- Reproductor de Twitch: necesita HTTPS (salvo `localhost`) y 400×300 como mínimo. Si no se cumple, botón a Twitch.
