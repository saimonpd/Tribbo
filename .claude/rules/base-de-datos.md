---
paths:
  - "tribbo/core/**"
  - "tribbo/api/**"
  - "migrations/**"
---
# Base de datos
- Antes de crear o cambiar tablas, usa la skill `supabase-postgres-best-practices`. Si choca con estas reglas, mandan estas.
- Solo la API abre sesiones de base de datos.
- La conexión siempre verifica el servidor con `certs/supabase-ca-2021.crt` (caduca en abril de 2031). Nunca `ssl="require"` ni sin `ssl`.
- Todo cambio de esquema es una migración de Alembic reversible. Nunca desde el panel ni el MCP.
- Las tablas van en el esquema `tribbo`, nunca en `public`: ahí Supabase da permisos a su API pública por defecto.
- Los tests normales usan SQLite. Lo propio de Postgres se prueba en `tests/test_supabase.py`, siempre con `rollback`.
- Cada tabla nueva activa RLS sin políticas en su migración: así la API pública de Supabase no enseña nada.
- Los IDs de Discord van en `BigInteger`; en JSON y HTML, como texto.
- Las reglas de unicidad (una participación por persona, un aviso por directo) son restricciones de la base de datos, no solo comprobaciones en código.
- Plan gratis: 500 MB y sin copias automáticas. Evita guardar datos que no se usen.
- La auditoría se borra a los 90 días.
