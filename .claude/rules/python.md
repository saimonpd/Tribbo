---
paths:
  - "**/*.py"
---
# Python
- Python 3.13 y tipos en todas las funciones públicas.
- Nombres de código en inglés; textos visibles, comentarios y docstrings en español.
- Bot y API son async: nada de `requests`, `time.sleep` ni consultas síncronas.
- Una sola sesión HTTP reutilizada por proceso, siempre con tiempo de espera.
- Fechas con zona horaria: se guardan en UTC y se muestran en `Europe/Madrid`.
- La configuración se lee en un único sitio con `pydantic-settings`, nunca con `os.environ` suelto.
