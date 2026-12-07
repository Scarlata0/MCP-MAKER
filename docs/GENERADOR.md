# Procedimiento: generar un módulo de web desde capturas

Instrucciones para Claude Code cuando el usuario pida "crea/actualiza el módulo de `<site>`".

## Entrada
- `captures/<site>/*.jsonl` (formato en [CONTRATO_SITES.md](CONTRATO_SITES.md#formato-de-captura)).
- Si existe, el `sites/<site>.py` actual (en ese caso, actualizar en vez de reescribir).

## Pasos

1. **Inventario de tareas:** lista las etiquetas `task` presentes y cuántas peticiones tiene cada una.
2. **Filtrar ruido:** descarta analítica, publicidad, telemetría, recursos estáticos y peticiones
   a dominios ajenos que no aporten datos.
3. **Por cada tarea**, identifica:
   - la petición o cadena de peticiones que produce el resultado (endpoint, método, parámetros);
   - qué parámetros son **variables** (compara varias grabaciones de la misma tarea si las hay) y
     cuáles son fijos;
   - el mecanismo de autenticación o CSRF que necesita;
   - los campos útiles de la respuesta.
4. **Escribe `sites/<site>.py`** siguiendo el contrato al pie de la letra: una función por tarea,
   docstrings en español, `WRITE_TOOLS`, `MIN_INTERVAL_S` y `SMOKE_TESTS` con argumentos de ejemplo
   **solo de lectura**.
5. **Prohibido** copiar al código cookies, tokens, IDs de sesión o datos personales que aparezcan
   en las capturas.
6. **Verifica** con `python -m mcp_maker.doctor <site>` y corrige. Si sale `SESION`, pide al
   usuario que inicie sesión con `python -m mcp_maker.login <site>`.
7. **Informa al usuario:** tools creadas, cuáles modifican datos y dudas o supuestos.

## Si la captura no basta

No inventes endpoints. Di qué falta y pide regrabar esa tarea concreta, por ejemplo: "graba
`search_film` dos veces con títulos distintos para distinguir los parámetros variables".
