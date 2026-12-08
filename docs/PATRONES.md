# Patrones de webs: lo aprendido

Base de conocimiento que crece con cada web generada. La lee Claude Code en las fases 1 y 3 de
[GENERADOR.md](GENERADOR.md) y la amplía en la fase 7 ("lo aprendido"). Idea tomada de la skill
de generación de OpenTabs (ver [IDEAS_OPENTABS.md](IDEAS_OPENTABS.md)).

**Solo patrones generales.** Nunca datos de una cuenta, cookies, tokens, IDs de usuario ni
capturas: el repositorio es público (reglas 1 y 2). Lo que sea un fallo de MCP-MAKER va al
[ROADMAP](ROADMAP.md), no aquí.

## Autenticación

| Patrón | Cómo se reconoce | Qué hace el módulo |
|---|---|---|
| Cookie de sesión | Las peticiones a la API llevan `Cookie` (aparece como `<redacted>`) y no hay `Authorization` | Nada: `ctx.request` comparte las cookies del perfil |
| CSRF en `<meta>` | `<meta name="csrf-token" content=...>` en el HTML; cabecera `X-CSRF-Token` en las escrituras | Auxiliar `_csrf_token(ctx)` que lee la página en tiempo de ejecución |
| CSRF en cookie (doble envío) | Cookie `csrftoken`/`XSRF-TOKEN` y la misma cadena en una cabecera o campo | `_csrf_token(ctx)` con `await ctx.cookies(BASE_URL)` (solo en ese auxiliar: lo vigila `lint`) |
| CSRF en campo oculto | `<input type="hidden" name="__csrf">` en el formulario | `_csrf_token(ctx)` que lee el formulario |
| Bearer en `localStorage` | `Authorization: Bearer` en las peticiones pero no en las cookies | Leerlo de la página en tiempo de ejecución (`page.evaluate` de una expresión FIJA del módulo); nunca copiarlo de la captura |
| Cabeceras de primera parte | Cabeceras propias (`X-Requested-With`, `X-<Web>-Client`) sin las que la API responde 400/403 | Constante `HEADERS` en el módulo (no son secretos) |
| API oficial con clave | Documentación pública, clave gratuita | `BROWSER = False`, clave en `.env` (plantilla `_template_api.py`) |

## Señales de error engañosas

- **403 que es sesión caducada:** muchas webs devuelven 403 (no 401) al caducar la sesión.
  `check_http(..., session=True)` lo trata como `SESSION_EXPIRED`.
- **403/503 que es antibot:** cabecera `cf-mitigated: challenge` o `window._cf_chl_opt` en el
  HTML. `check_http` lo detecta primero y lanza `ANTIBOT:`; lo resuelve el usuario a mano
  (regla 7).
- **Error dentro de un 200:** APIs (sobre todo GraphQL) que responden 200 con `{"errors": [...]}`.
  Comprobar el cuerpo, no solo el código.
- **Redirección al login:** `r.url` termina en la página de login aunque el código sea 200:
  `SESSION_EXPIRED:`.

## Paginación

- `page`/`limit` u `offset`/`limit`: exponer `page: int = 1` y `limit: int` con un máximo.
- Cursor (`next`, `after`, `cursor`): devolver el cursor en la respuesta y aceptarlo como
  parámetro; no recorrer todas las páginas en una sola llamada.
- Si una tool necesita varias peticiones, el runtime ya respeta `MIN_INTERVAL_S` entre ellas.

## Antibot

- Comprobar 2-3 rutas clave en la fase 1, antes de proponer el catálogo: el reto puede aparecer
  en unas rutas sí y en otras no (búsqueda y escrituras suelen ser las más protegidas).
- `ctx.request` recibe el reto aunque el navegador cargue la página: en el módulo, pedir desde
  la página con `runtime.browser_fetch` y llamar a `runtime.pass_challenge(page)` tras navegar.
- Cloudflare pide verificación a los navegadores headless aunque se resuelva una vez: usar
  `HEADLESS = False`. La cookie `cf_clearance` va ligada al user-agent: el modo sigiloso
  (`MCP_STEALTH=1`) debe estar igual en `login` y en el servidor.
- Si el reto aparece, lo resuelve el usuario en la ventana o con `mcp_maker.login`; si aun así
  no se puede usar la web, se documenta como no compatible.

## Webs concretas (resumen, sin datos de cuenta)

- **Open Library** (`sites/openlibrary.py`): API oficial y pública, sin clave. `search.json`
  con `fields=` para recortar la respuesta; las portadas y los libros digitales están en
  `archive.org` (aviso esperado de `lint`). Rate limit de cortesía: 1 s.
- **Letterboxd** (`sites/letterboxd.py`): Cloudflare muestra su reto a `ctx.request` en
  búsqueda, reseñas, `/films/` filtrado y `/s/*`. Funciona con ventana (`HEADLESS = False`),
  modo sigiloso y `browser_fetch`; lecturas del HTML con extractores JS fijos (`DOMParser`) y
  escrituras por la API interna `/api/v0` con `X-CSRF-TOKEN`. Las rutas de escritura no se ven
  en el tráfico si el botón es un componente React: se sacan de los bundles JS estáticos. Los
  formularios HTML de la página pueden estar obsoletos.
