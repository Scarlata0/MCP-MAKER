"""Letterboxd (letterboxd.com): películas, reseñas, diarios, watchlists y listas.

Letterboxd no tiene API pública (la oficial es una beta privada con acceso por solicitud), así
que el módulo lee el HTML de la web desde el navegador del perfil. Las páginas se piden con
`runtime.browser_fetch` (la web está detrás de Cloudflare) y se analizan dentro de la propia
pestaña con extractores JavaScript fijos (`DOMParser` + selectores), definidos abajo como
constantes: el runtime nunca ejecuta código escrito en tiempo de ejecución.

Marcadores estables usados:
- Cuadrículas de películas: elementos `LazyPoster` con `data-item-slug`, `data-item-name`.
- Ficha de película: JSON-LD (`application/ld+json`, tipo `Movie`).
- Reseñas: `article.production-viewing`; diario: `tr.diary-entry-row`; listas:
  `article.list-summary`.
- Búsqueda: fragmento `/s/search/films/<texto>/`; catálogo: fragmento
  `/csi/films/films-browser-list/...` (los que carga la propia web por AJAX).

Las escrituras usan la sesión del perfil y el token CSRF que la web publica en la página
(`supermodelCSRF`), leído en cada llamada, y salen desde la propia pestaña como las de la web:
- watchlist: `PATCH /api/v0/me/watchlist/<lid>` con `{"inWatchlist": bool}` y la cabecera
  `X-CSRF-TOKEN` (API interna que usa el botón Watchlist);
- diario: `POST /api/v0/production-log-entries` con el mismo cuerpo JSON que el botón "Log".

Uso: activa el modo sigiloso con `MCP_STEALTH=1` en `.env` (antes del login: la verificación de
Cloudflare va ligada al user-agent), inicia sesión con `python -m mcp_maker.login letterboxd` y
resuelve tú el reto si aparece. Las escrituras piden confirmación (permiso `ask`).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from mcp_maker import runtime

SITE = "letterboxd"
BASE_URL = "https://letterboxd.com"
LOGIN_URL: str | None = "https://letterboxd.com/sign-in/"
WRITE_TOOLS: set[str] = {"add_to_watchlist", "remove_from_watchlist", "log_film"}
MIN_INTERVAL_S = 1.5
HEADLESS = False                          # sin ventana Cloudflare pide verificación; con ella pasa
SMOKE_TESTS: dict[str, dict] = {
    "search_films": {"query": "dune", "limit": 3},
    "get_film": {"slug": "dune-part-two"},
    "get_film_reviews": {"slug": "dune-part-two", "limit": 3},
    "browse_films": {"sort": "popular", "period": "week", "limit": 5},
    "get_member_diary": {"username": "davidehrlich", "limit": 3},
    "get_member_films": {"username": "davidehrlich", "limit": 3},
    "get_watchlist": {"username": "dave", "limit": 3},
    "get_member_lists": {"username": "davidehrlich", "limit": 3},
    "get_list": {"username": "davidehrlich", "list_slug": "the-best-films-of-2024", "limit": 3},
}

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_USER_RE = re.compile(r"^[A-Za-z0-9_]{1,40}$")
_NAME_YEAR_RE = re.compile(r"^(.*?)(?: \((\d{4})\))?$")

# --- Extractores fijos (se ejecutan en la pestaña de letterboxd.com sobre el HTML pedido) ---

_PARSE = "const doc = new DOMParser().parseFromString(html, 'text/html');"
_TEXT = "const txt = (el) => el ? el.textContent.replace(/\\s+/g, ' ').trim() : null;"
_HAS_NEXT = "const hasNext = !!doc.querySelector('.paginate-nextprev a.next, a.next');"

_JS_POSTERS = (
    "([html]) => {" + _PARSE + _TEXT + _HAS_NEXT + """
  const items = [...doc.querySelectorAll('[data-component-class="LazyPoster"][data-item-slug]')]
    .map((el) => {
      const li = el.closest('li');
      const r = li && li.querySelector('.poster-viewingdata .rating, .rating');
      const m = r && r.className.match(/rated-(\\d+)/);
      return {
        slug: el.dataset.itemSlug,
        name: el.dataset.itemName || el.dataset.itemFullDisplayName,
        link: el.dataset.itemLink,
        avg: li ? li.dataset.averageRating || null : null,
        owner_rating: li ? li.dataset.ownerRating || null : null,
        member_rating: m ? m[1] : null,
        has_review: !!(li && li.querySelector('.review-micro')),
      };
    });
  const noResults = doc.querySelector('.no-results');
  return {items, hasNext, noResults: !!noResults};
}"""
)

_JS_SEARCH = (
    "([html]) => {" + _PARSE + _TEXT + """
  const items = [...doc.querySelectorAll('li.search-result')].map((li) => {
    const p = li.querySelector('[data-component-class="LazyPoster"]');
    if (!p) return null;
    const dirs = [...li.querySelectorAll('.film-metadata a[href^="/director/"]')].map(txt);
    return {slug: p.dataset.itemSlug, name: p.dataset.itemName, link: p.dataset.itemLink,
            directors: dirs};
  }).filter(Boolean);
  return {items, noResults: !!doc.querySelector('.no-results')};
}"""
)

_JS_FILM = (
    "([html]) => {" + _PARSE + _TEXT + """
  let ld = null;
  for (const s of doc.querySelectorAll('script[type="application/ld+json"]')) {
    try {
      const raw = s.textContent.replace(/\\/\\*\\s*<!\\[CDATA\\[\\s*\\*\\//, '')
                               .replace(/\\/\\*\\s*\\]\\]>\\s*\\*\\//, '');
      const d = JSON.parse(raw);
      if (d && d['@type'] === 'Movie') { ld = d; break; }
    } catch (e) {}
  }
  const meta = (n) => {
    const el = doc.querySelector(`meta[property="${n}"], meta[name="${n}"]`);
    return el ? el.getAttribute('content') : null;
  };
  const year = doc.querySelector('.releasedate a, a[href^="/films/year/"]');
  return {
    ld,
    nameYear: meta('production:name-and-year') || meta('og:title'),
    year: txt(year),
    tagline: txt(doc.querySelector('.review .tagline, h4.tagline')),
    themes: [...doc.querySelectorAll('a[href^="/films/theme/"], a[href^="/films/mini-theme/"]')]
              .map(txt).filter(Boolean),
  };
}"""
)

_JS_REVIEWS = (
    "([html]) => {" + _PARSE + _TEXT + _HAS_NEXT + """
  const items = [...doc.querySelectorAll('article.production-viewing')].map((a) => {
    const svg = a.querySelector('.inline-rating svg, svg.-rating');
    const av = a.querySelector('a.avatar');
    const ctx = a.querySelector('a.context');
    const likes = a.querySelector('[data-component-class="LikeComponent"]');
    const body = a.querySelector('.js-review-body');
    return {
      username: av ? av.getAttribute('href').replace(/\\//g, '') : null,
      display_name: txt(a.querySelector('.displayname')),
      stars: svg ? svg.getAttribute('aria-label') : null,
      date: (a.querySelector('time[datetime]') || {}).dateTime || null,
      rewatch: !!(ctx && /rewatched/i.test(ctx.textContent)),
      text: txt(body),
      has_more_text: !!(body && body.dataset.fullTextUrl && a.querySelector('.collapsed-text, .reveal')),
      likes: likes && likes.dataset.count ? Number(likes.dataset.count) : null,
      link: ctx ? ctx.getAttribute('href') : null,
    };
  });
  return {items, hasNext};
}"""
)

_JS_DIARY = (
    "([html]) => {" + _PARSE + _TEXT + _HAS_NEXT + """
  const items = [...doc.querySelectorAll('tr.diary-entry-row')].map((tr) => {
    const p = tr.querySelector('[data-component-class="LazyPoster"]');
    const day = tr.querySelector('a.daydate');
    const r = tr.querySelector('.rating[class*="rated-"]');
    const m = r && r.className.match(/rated-(\\d+)/);
    const rw = tr.querySelector('td.col-rewatch');
    const rev = tr.querySelector('td.col-review a');
    return {
      day_link: day ? day.getAttribute('href') : null,
      slug: p ? p.dataset.itemSlug : null,
      name: p ? p.dataset.itemName : null,
      rating: m ? m[1] : null,
      rewatch: !!(rw && !rw.classList.contains('icon-status-off')),
      review_link: rev ? rev.getAttribute('href') : null,
    };
  });
  return {items, hasNext};
}"""
)

_JS_LISTS = (
    "([html]) => {" + _PARSE + _TEXT + _HAS_NEXT + """
  const items = [...doc.querySelectorAll('article.list-summary')].map((a) => {
    const link = a.querySelector('h2.name a, .name a');
    const count = txt(a.querySelector('.content-reactions-strip .value, .value'));
    const likes = a.querySelector('a[href$="/likes/"] .label');
    return {
      name: txt(link),
      link: link ? link.getAttribute('href') : null,
      films: count,
      likes: txt(likes),
      description: txt(a.querySelector('.notes, .body-text')),
    };
  });
  return {items, hasNext};
}"""
)

_JS_LIST_META = (
    "([html]) => {" + _PARSE + _TEXT + """
  const meta = (n) => {
    const el = doc.querySelector(`meta[property="${n}"], meta[name="${n}"]`);
    return el ? el.getAttribute('content') : null;
  };
  return {title: meta('og:title'), description: meta('og:description'),
          ranked: !!doc.querySelector('.numbered-list-item')};
}"""
)

_JS_CSRF = "() => (typeof supermodelCSRF === 'string' ? supermodelCSRF : null)"
_JS_LOGGED_IN = "() => (typeof person === 'object' && person ? !!person.loggedIn : false)"


# --------------------------------------------------------------------------------- lecturas


async def search_films(ctx: Any, query: str, limit: int = 10) -> list[dict]:
    """Busca películas por título. Devuelve slug (id para las demás tools), título, año,
    directores y url de cada resultado (máximo 20)."""
    query = query.strip()
    if not query:
        raise RuntimeError("search_films: query vacío")
    data = await _extract(ctx, f"/s/search/films/{quote(query, safe='')}/", _JS_SEARCH,
                          "search_films")
    out = []
    for it in data["items"][: max(1, min(limit, 20))]:
        title, year = _split_name(it["name"])
        out.append({"slug": it["slug"], "title": title, "year": year,
                    "directors": it["directors"], "url": BASE_URL + it["link"]})
    return out


async def get_film(ctx: Any, slug: str) -> dict:
    """Ficha de una película por su slug (p. ej. 'dune-part-two'). Devuelve título, año,
    directores, reparto principal, géneros, países, duración en minutos, sinopsis, lema, nota
    media de Letterboxd (0,5-5), número de votos y de reseñas, y url."""
    slug = _check_slug(slug, "get_film")
    data = await _extract(ctx, f"/film/{slug}/", _JS_FILM, "get_film")
    ld = data.get("ld")
    if not ld:
        raise RuntimeError(f"get_film: la página de '{slug}' no trae los datos de la película")
    title, year = _split_name(data.get("nameYear") or ld.get("name", ""))
    agg = ld.get("aggregateRating") or {}
    return {
        "slug": slug,
        "title": ld.get("name") or title,
        "year": year or _int(data.get("year")),
        "directors": [p.get("name") for p in ld.get("director", []) if p.get("name")],
        "cast": [p.get("name") for p in ld.get("actor", [])[:10] if p.get("name")],
        "genres": ld.get("genre", []),
        "countries": [c.get("name") for c in ld.get("countryOfOrigin", []) if c.get("name")],
        "runtime_min": _iso_minutes(ld.get("duration")),
        "synopsis": ld.get("description"),
        "tagline": data.get("tagline"),
        "themes": list(dict.fromkeys(data.get("themes") or []))[:8],
        "rating": agg.get("ratingValue"),
        "rating_count": agg.get("ratingCount"),
        "review_count": agg.get("reviewCount"),
        "url": f"{BASE_URL}/film/{slug}/",
    }


_REVIEW_SORTS = {
    "popular": "by/activity/",
    "recent": "by/added/",
    "highest": "by/entry-rating/",
    "lowest": "by/entry-rating-lowest/",
}


async def get_film_reviews(
    ctx: Any, slug: str, sort: str = "popular", page: int = 1, limit: int = 12
) -> dict:
    """Reseñas de una película. sort: 'popular', 'recent', 'highest' o 'lowest'. Devuelve las
    reseñas (usuario, nota en estrellas 0,5-5, fecha, si es revisionado, texto, likes y url) y
    si hay más páginas. Los textos largos salen recortados como en la web."""
    slug = _check_slug(slug, "get_film_reviews")
    if sort not in _REVIEW_SORTS:
        raise RuntimeError(f"get_film_reviews: sort debe ser uno de {sorted(_REVIEW_SORTS)}")
    path = f"/film/{slug}/reviews/{_REVIEW_SORTS[sort]}{_page(page)}"
    data = await _extract(ctx, path, _JS_REVIEWS, "get_film_reviews")
    reviews = [
        {
            "username": it["username"],
            "display_name": it["display_name"],
            "rating": _stars(it["stars"]),
            "date": it["date"],
            "rewatch": it["rewatch"],
            "text": it["text"],
            "likes": it["likes"],
            "url": BASE_URL + it["link"] if it["link"] else None,
        }
        for it in data["items"][: max(1, limit)]
    ]
    return {"slug": slug, "page": page, "has_more": data["hasNext"], "reviews": reviews}


_BROWSE_SORTS = {"popular", "rating", "release", "name"}
_PERIODS = {"all": "", "week": "this/week/", "month": "this/month/", "year": "this/year/"}


async def browse_films(
    ctx: Any,
    sort: str = "popular",
    period: str = "week",
    genre: str = "",
    year: int = 0,
    decade: int = 0,
    page: int = 1,
    limit: int = 24,
) -> dict:
    """Explora el catálogo de Letterboxd. sort: 'popular' (con period 'week', 'month', 'year'
    o 'all'), 'rating' (mejor valoradas), 'release' (más recientes) o 'name'. Filtros
    opcionales: genre en inglés con guiones ('horror', 'science-fiction'), year (2024) o
    decade (1990). Devuelve slug, título, año, nota media (si la hay) y url, y si hay más."""
    if sort not in _BROWSE_SORTS:
        raise RuntimeError(f"browse_films: sort debe ser uno de {sorted(_BROWSE_SORTS)}")
    if period not in _PERIODS:
        raise RuntimeError(f"browse_films: period debe ser uno de {sorted(_PERIODS)}")
    path = "popular/" + _PERIODS[period] if sort == "popular" else f"by/{sort}/"
    if genre:
        g = genre.strip().lower().replace(" ", "-")
        if not _SLUG_RE.match(g):
            raise RuntimeError("browse_films: genre no válido")
        path += f"genre/{g}/"
    if year:
        path += f"year/{int(year)}/"
    elif decade:
        path += f"decade/{int(decade) // 10 * 10}s/"
    url = f"/csi/films/films-browser-list/{path}{_page(page)}?esiAllowFilters=true"
    data = await _extract(ctx, url, _JS_POSTERS, "browse_films")
    films = []
    for it in data["items"][: max(1, limit)]:
        title, y = _split_name(it["name"])
        films.append({"slug": it["slug"], "title": title, "year": y,
                      "rating": _float(it["avg"]), "url": BASE_URL + it["link"]})
    return {"page": page, "has_more": data["hasNext"], "films": films}


async def get_member_diary(ctx: Any, username: str, page: int = 1, limit: int = 50) -> dict:
    """Diario de un miembro (películas registradas por fecha, más recientes primero). Devuelve
    fecha de visionado, slug, título, año, nota del miembro (0,5-5 o null), si fue revisionado,
    url de su reseña si escribió una, y si hay más páginas."""
    username = _check_user(username, "get_member_diary")
    data = await _extract(ctx, f"/{username}/diary/{_page(page)}", _JS_DIARY,
                          "get_member_diary")
    entries = []
    for it in data["items"][: max(1, limit)]:
        title, year = _split_name(it["name"] or "")
        entries.append({
            "date": _diary_date(it["day_link"]),
            "slug": it["slug"],
            "title": title,
            "year": year,
            "rating": _half(it["rating"]),
            "rewatch": it["rewatch"],
            "review_url": BASE_URL + it["review_link"] if it["review_link"] else None,
        })
    return {"username": username, "page": page, "has_more": data["hasNext"], "entries": entries}


async def get_member_films(ctx: Any, username: str, page: int = 1, limit: int = 72) -> dict:
    """Películas vistas por un miembro (orden de la web: más recientes primero). Devuelve slug,
    título, año, nota del miembro (0,5-5 o null), si tiene reseña, url, y si hay más páginas."""
    username = _check_user(username, "get_member_films")
    data = await _extract(ctx, f"/{username}/films/{_page(page)}", _JS_POSTERS,
                          "get_member_films")
    films = []
    for it in data["items"][: max(1, limit)]:
        title, year = _split_name(it["name"])
        films.append({"slug": it["slug"], "title": title, "year": year,
                      "rating": _half(it["member_rating"]), "has_review": it["has_review"],
                      "url": BASE_URL + it["link"]})
    return {"username": username, "page": page, "has_more": data["hasNext"], "films": films}


async def get_watchlist(ctx: Any, username: str, page: int = 1, limit: int = 28) -> dict:
    """Watchlist (películas pendientes) de un miembro. Devuelve slug, título, año y url, y si hay
    más páginas. Lista vacía si la watchlist está vacía u oculta por el miembro."""
    username = _check_user(username, "get_watchlist")
    data = await _extract(ctx, f"/{username}/watchlist/{_page(page)}", _JS_POSTERS,
                          "get_watchlist")
    films = []
    for it in data["items"][: max(1, limit)]:
        title, year = _split_name(it["name"])
        films.append({"slug": it["slug"], "title": title, "year": year,
                      "url": BASE_URL + it["link"]})
    return {"username": username, "page": page, "has_more": data["hasNext"], "films": films}


async def get_member_lists(ctx: Any, username: str, page: int = 1, limit: int = 12) -> dict:
    """Listas públicas de un miembro. Devuelve nombre, list_slug (para get_list), número de
    películas, likes, descripción (recortada) y url de cada lista, y si hay más páginas."""
    username = _check_user(username, "get_member_lists")
    data = await _extract(ctx, f"/{username}/lists/{_page(page)}", _JS_LISTS,
                          "get_member_lists")
    lists = []
    for it in data["items"][: max(1, limit)]:
        link = it["link"] or ""
        m = re.search(r"/list/([^/]+)/", link)
        lists.append({
            "name": it["name"],
            "list_slug": m.group(1) if m else None,
            "films": _int((it["films"] or "").split(" ")[0].split(" ")[0].replace(",", "")),
            "likes": _count(it["likes"]),
            "description": it["description"],
            "url": BASE_URL + link if link else None,
        })
    return {"username": username, "page": page, "has_more": data["hasNext"], "lists": lists}


async def get_list(
    ctx: Any, username: str, list_slug: str, page: int = 1, limit: int = 100
) -> dict:
    """Películas de una lista de un miembro (list_slug sale de get_member_lists o de la url
    /<usuario>/list/<list_slug>/). Devuelve título y descripción de la lista, si es ranking, y
    sus películas (posición, slug, título, año, url), y si hay más páginas."""
    username = _check_user(username, "get_list")
    list_slug = _check_slug(list_slug, "get_list")
    html = await _get_html(ctx, f"/{username}/list/{list_slug}/{_page(page)}", "get_list")
    page_obj = _page_for(ctx)
    meta = await page_obj.evaluate(_JS_LIST_META, [html])
    data = await page_obj.evaluate(_JS_POSTERS, [html])
    offset = (max(1, page) - 1) * 100
    films = []
    for i, it in enumerate(data["items"][: max(1, limit)]):
        title, year = _split_name(it["name"])
        films.append({"position": offset + i + 1, "slug": it["slug"], "title": title,
                      "year": year, "url": BASE_URL + it["link"]})
    return {"username": username, "list_slug": list_slug, "title": meta.get("title"),
            "description": meta.get("description"), "ranked": meta.get("ranked"),
            "page": page, "has_more": data["hasNext"], "films": films}


# ------------------------------------------------------------------------------- escrituras


async def add_to_watchlist(ctx: Any, slug: str) -> dict:
    """Añade una película a la watchlist de tu cuenta (modifica datos; requiere sesión).
    Devuelve el slug y in_watchlist=True."""
    slug = _check_slug(slug, "add_to_watchlist")
    await _set_watchlist(ctx, slug, True, "add_to_watchlist")
    return {"slug": slug, "in_watchlist": True}


async def remove_from_watchlist(ctx: Any, slug: str) -> dict:
    """Quita una película de la watchlist de tu cuenta (modifica datos; requiere sesión).
    Devuelve el slug e in_watchlist=False."""
    slug = _check_slug(slug, "remove_from_watchlist")
    await _set_watchlist(ctx, slug, False, "remove_from_watchlist")
    return {"slug": slug, "in_watchlist": False}


async def log_film(
    ctx: Any,
    slug: str,
    date: str = "",
    rating: float = 0,
    review: str = "",
    liked: bool = False,
    rewatch: bool = False,
    contains_spoilers: bool = False,
) -> dict:
    """Registra una película en el diario de tu cuenta, como el botón 'Log' de la web
    (modifica datos; requiere sesión). date: 'AAAA-MM-DD' (vacío = sin fecha: solo la marca
    como vista); rating de 0,5 a 5 en pasos de 0,5 (0 = sin nota); review opcional; liked la
    marca con 'me gusta'; rewatch exige date. Devuelve lo registrado y el id de la entrada."""
    slug = _check_slug(slug, "log_film")
    if rating and not (0.5 <= rating <= 5 and (rating * 2) == int(rating * 2)):
        raise RuntimeError("log_film: rating debe ir de 0.5 a 5 en pasos de 0.5 (o 0)")
    if date and not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        raise RuntimeError("log_film: date debe tener el formato AAAA-MM-DD")
    if rewatch and not date:
        raise RuntimeError("log_film: rewatch requiere date (la web solo lo guarda en el diario)")
    ident = await _film_identifier(ctx, slug, "log_film")
    # Mismo cuerpo que arma el botón "Log" de la web (_composeCreateLogEntryRequest).
    body: dict[str, Any] = {"productionId": ident["lid"], "tags": [], "like": bool(liked)}
    if date:
        body["diaryDetails"] = {"diaryDate": date, "rewatch": bool(rewatch)}
    if review:
        body["review"] = {"text": review, "containsSpoilers": bool(contains_spoilers)}
    if rating:
        body["rating"] = float(rating)
    page = await _session(ctx, "log_film")
    token = await _csrf(page, "log_film")
    r = await page.evaluate(_JSON_SEND_JS,
                            ["POST", f"{BASE_URL}/api/v0/production-log-entries", body, token])
    data = _check_write(r, "log_film", slug)
    entry = data.get("logEntry") or {} if isinstance(data, dict) else {}
    return {"slug": slug, "entry_id": entry.get("id"), "date": date or None,
            "rating": rating or None, "liked": liked, "rewatch": rewatch,
            "review": bool(review)}


async def _set_watchlist(ctx: Any, slug: str, value: bool, fn: str) -> None:
    """PATCH a la API interna de la web (/api/v0/me/watchlist/<lid>), como el botón Watchlist."""
    ident = await _film_identifier(ctx, slug, fn)
    page = await _session(ctx, fn)
    token = await _csrf(page, fn)
    url = f"{BASE_URL}/api/v0/me/watchlist/{quote(ident['lid'], safe='')}"
    r = await page.evaluate(_JSON_SEND_JS, ["PATCH", url, {"inWatchlist": value}, token])
    _check_write(r, fn, slug)


# -------------------------------------------------------------------------------- auxiliares


def _page_for(ctx: Any) -> Any:
    """Pestaña de letterboxd.com abierta (la deja abierta `runtime.browser_fetch`)."""
    for p in ctx.pages:
        if not p.is_closed() and p.url.startswith(BASE_URL):
            return p
    raise RuntimeError("no hay ninguna pestaña de letterboxd.com abierta")


async def _get_html(ctx: Any, path: str, fn: str) -> str:
    r = await runtime.browser_fetch(ctx, BASE_URL + path, BASE_URL + "/")
    status = r["status"]
    if status == 404:
        raise RuntimeError(f"{fn}: no existe ({path})")
    if status in (401, 403):
        raise RuntimeError(f"{runtime.SESSION_EXPIRED}: {fn} devolvió HTTP {status}")
    if status >= 400:
        raise RuntimeError(f"{fn}: HTTP {status}")
    return r["body"]


async def _extract(ctx: Any, path: str, js: str, fn: str) -> dict:
    html = await _get_html(ctx, path, fn)
    return await _page_for(ctx).evaluate(js, [html])


async def _session(ctx: Any, fn: str) -> Any:
    """Pestaña con sesión iniciada; lanza SESSION_EXPIRED si no la hay."""
    try:
        page = _page_for(ctx)
    except RuntimeError:
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(BASE_URL + "/", wait_until="domcontentloaded")
        await runtime.pass_challenge(page)
    if not await page.evaluate(_JS_LOGGED_IN):
        await page.goto(BASE_URL + "/", wait_until="domcontentloaded")
        await runtime.pass_challenge(page)
        if not await page.evaluate(_JS_LOGGED_IN):
            raise RuntimeError(f"{runtime.SESSION_EXPIRED}: {fn} necesita la sesión de "
                               f"Letterboxd iniciada en el perfil")
    return page


async def _csrf(page: Any, fn: str) -> str:
    token = await page.evaluate(_JS_CSRF)
    if not token:
        raise RuntimeError(f"{runtime.SESSION_EXPIRED}: {fn} no encontró el token CSRF")
    return token


_JSON_SEND_JS = """async ([method, url, body, token]) => {
  const r = await fetch(url, {method, credentials: 'include',
    body: JSON.stringify(body),
    headers: {'Content-Type': 'application/json; charset=UTF-8', 'Accept': 'application/json',
              'X-CSRF-TOKEN': token}});
  const text = await r.text();
  let data = null;
  try { data = JSON.parse(text); } catch (e) {}
  return {status: r.status, challenge: r.headers.get('cf-mitigated') === 'challenge', data,
          snippet: data ? null : text.slice(0, 300)};
}"""


def _check_write(r: dict, fn: str, slug: str) -> Any:
    """Interpreta la respuesta de una escritura y lanza el error adecuado."""
    status, data = r["status"], r.get("data")
    if r.get("challenge"):
        raise RuntimeError(f"{runtime.CHALLENGE_REQUIRED}: la web pide verificación humana")
    if status == 401:
        raise RuntimeError(f"{runtime.SESSION_EXPIRED}: {fn} devolvió HTTP 401")
    if status == 404:
        raise RuntimeError(f"{fn}: la película '{slug}' no existe")
    failed = isinstance(data, dict) and data.get("result") is False
    if status >= 400 or failed:
        detail = ""
        if isinstance(data, dict):
            detail = data.get("messages") or data.get("message") or data.get("errorCodes") or ""
        detail = detail or r.get("snippet") or ""
        if status == 403:
            raise RuntimeError(f"{runtime.SESSION_EXPIRED}: {fn} devolvió HTTP 403 {detail}".strip())
        raise RuntimeError(f"{fn}: la web rechazó la acción (HTTP {status}) {detail}".strip())
    return data or {}


_IDENT_RE = re.compile(r'<meta (?:name|property)="production:identifier" content="([^"]+)"')


async def _film_identifier(ctx: Any, slug: str, fn: str) -> dict:
    """Identificadores internos de la película (lid corto y uid 'film:<n>'), de su ficha."""
    import html as _html
    import json as _json

    page_html = await _get_html(ctx, f"/film/{slug}/", fn)
    m = _IDENT_RE.search(page_html)
    try:
        ident = _json.loads(_html.unescape(m.group(1))) if m else {}
    except ValueError:
        ident = {}
    if not ident.get("lid") or not str(ident.get("uid", "")).startswith("film:"):
        raise RuntimeError(f"{fn}: no se encontró el id interno de '{slug}'")
    return {"lid": ident["lid"], "uid": ident["uid"]}


def _check_slug(slug: str, fn: str) -> str:
    slug = (slug or "").strip().strip("/").lower()
    if slug.startswith("film/"):
        slug = slug[5:]
    if not _SLUG_RE.match(slug):
        raise RuntimeError(f"{fn}: slug no válido {slug!r} (p. ej. 'dune-part-two')")
    return slug


def _check_user(username: str, fn: str) -> str:
    username = (username or "").strip().strip("/").lstrip("@")
    if not _USER_RE.match(username):
        raise RuntimeError(f"{fn}: nombre de usuario no válido {username!r}")
    return username


def _page(page: int) -> str:
    return f"page/{int(page)}/" if page and int(page) > 1 else ""


def _split_name(name: str) -> tuple[str, int | None]:
    m = _NAME_YEAR_RE.match((name or "").strip())
    return (m.group(1), int(m.group(2)) if m.group(2) else None) if m else (name, None)


def _int(v: Any) -> int | None:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _float(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _half(v: Any) -> float | None:
    """Nota interna de Letterboxd (1-10, medias estrellas) a estrellas (0,5-5)."""
    n = _int(v)
    return n / 2 if n else None


def _stars(label: str | None) -> float | None:
    if not label:
        return None
    n = label.count("★") + (0.5 if "½" in label else 0)
    return n or None


def _count(v: str | None) -> int | None:
    """'1,234' o '12K' a entero."""
    if not v:
        return None
    s = v.strip().upper().replace(",", "")
    mult = 1000 if s.endswith("K") else 1_000_000 if s.endswith("M") else 1
    try:
        return int(float(s.rstrip("KM")) * mult)
    except ValueError:
        return None


def _iso_minutes(d: str | None) -> int | None:
    m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?$", d or "")
    if not m or not any(m.groups()):
        return None
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0)


def _diary_date(link: str | None) -> str | None:
    m = re.search(r"/for/(\d{4})/(\d{2})/(\d{2})/", link or "")
    return "-".join(m.groups()) if m else None
