"""Open Library (openlibrary.org): catálogo abierto de libros del Internet Archive.

Usa la API oficial, pública y gratuita (https://openlibrary.org/developers/api), sin clave ni
sesión. Límite documentado: ~1 petición/s para clientes no identificados.
"""

from __future__ import annotations

import math
import re

SITE = "openlibrary"
BASE_URL = "https://openlibrary.org"
LOGIN_URL: str | None = None
BROWSER = False
WRITE_TOOLS: set[str] = set()
MIN_INTERVAL_S = 1.0
SMOKE_TESTS: dict[str, dict] = {
    "search_books": {"query": "dune", "limit": 3},
    "get_book": {"work_id": "OL893414W"},
    "get_editions": {"work_id": "OL893414W", "limit": 3},
    "get_by_isbn": {"isbn": "9780441172719"},
    "search_authors": {"query": "frank herbert", "limit": 3},
    "get_author": {"author_id": "OL79034A", "works_limit": 3},
    "browse_subject": {"subject": "science fiction", "limit": 3},
    "trending_books": {"period": "weekly", "limit": 3},
    "advanced_search": {"subject": "science fiction", "year_from": 1950, "year_to": 1970,
                        "min_ratings": 50, "sort": "rating", "limit": 3},
    "find_similar_books": {"work_id": "OL893414W", "limit": 3},
    "subject_overview": {"subject": "science fiction"},
    "compare_books": {"work_ids": ["OL893414W", "OL27448W"]},
    "find_free_ebooks": {"subject": "mystery", "limit": 3},
    "author_timeline": {"author_id": "OL79034A", "limit": 5, "min_editions": 5},
}

HEADERS = {"User-Agent": "mcp-maker (uso personal)", "Accept": "application/json"}
COVER_URL = "https://covers.openlibrary.org/b/id/{}-M.jpg"
SEARCH_FIELDS = (
    "key,title,author_name,author_key,first_publish_year,edition_count,ratings_average,"
    "ratings_count,want_to_read_count,already_read_count,cover_i,isbn,language,ebook_access"
)
SORTS = {"relevance", "new", "old", "rating", "editions", "want_to_read", "already_read",
         "currently_reading", "readinglog", "title", "random"}
PERIODS = {"now", "daily", "weekly", "monthly", "yearly", "forever"}

# Temas tan amplios que casi cualquier obra del género los comparte: en find_similar_books
# pesan poco y no bastan por sí solos para considerar parecido un libro (se comparan con _norm).
GENERIC_SUBJECTS = {
    "science fiction", "american science fiction", "english science fiction",
    "fiction science fiction general", "fiction science fiction", "science fiction american",
    "hugo award winner", "nebula award winner", "award winners", "fantasy",
    "fiction fantasy general", "fantasy fiction", "classics", "classic literature",
    "adventure stories", "adventure fiction", "novels", "fiction general", "literary fiction",
    "young adult fiction", "fiction action adventure", "fiction thrillers general",
    "speculative fiction", "popular literature", "english fiction", "american fiction",
}
GENERIC_WEIGHT = 0.25
# Qué significa cada valor de ebook_access, para que el agente no confunda gratis con dominio
# público ni préstamo con lectura libre.
ACCESS_LABELS = {
    "public": "lectura libre sin cuenta (dominio público o licencia abierta)",
    "borrowable": "préstamo digital gratis con cuenta de Open Library",
    "printdisabled": "solo para personas con discapacidad lectora",
    "no_ebook": "sin ebook en Open Library",
}


async def search_books(
    ctx,
    query: str,
    author: str = "",
    language: str = "",
    sort: str = "relevance",
    limit: int = 10,
    page: int = 1,
) -> dict:
    """Busca libros (obras) por texto, con filtro opcional de autor e idioma (código de 3 letras:
    spa, eng, fre...). sort: relevance, new, old, rating, editions, want_to_read, already_read,
    title o random. Es el punto de partida para obtener el work_id que piden las demás tools.
    Devuelve el total y, por obra: work_id, título, autores, año, ediciones, valoración,
    lectores, acceso al ebook, portada, algunos ISBN y url."""
    if len(query.strip()) < 3 and not author.strip():
        raise RuntimeError("search_books: la búsqueda necesita al menos 3 caracteres")
    params = {"q": query, "fields": SEARCH_FIELDS, "limit": _clamp(limit, 1, 100),
              "page": max(1, page)}
    if author:
        params["author"] = author
    if language:
        params["language"] = language
    if sort and sort != "relevance":
        if sort not in SORTS:
            raise RuntimeError(f"search_books: sort no válido ({sort}); usa uno de {sorted(SORTS)}")
        params["sort"] = sort
    data = await _get(ctx, "/search.json", "search_books", params)
    return {"total": data.get("numFound", 0), "page": max(1, page),
            "results": [_doc(d) for d in data.get("docs", [])]}


async def get_book(ctx, work_id: str) -> dict:
    """Ficha de una obra por su work_id (p. ej. OL893414W): título, autores, descripción, temas,
    primera publicación, portada, valoraciones (media, total y reparto 1-5 estrellas) y lectores
    (quieren leer, leyendo, leído).
    El work_id sale de search_books (u otra búsqueda): no lo escribas de memoria."""
    wid = _norm_id(work_id, "W", "get_book")
    work = await _get(ctx, f"/works/{wid}.json", "get_book")
    fields = ("key,author_name,author_key,first_publish_year,edition_count,language,"
              "ratings_average,ratings_count,ratings_count_1,ratings_count_2,ratings_count_3,"
              "ratings_count_4,ratings_count_5,want_to_read_count,currently_reading_count,"
              "already_read_count")
    found = await _get(ctx, "/search.json", "get_book", {"q": f"key:/works/{wid}", "fields": fields})
    s = (found.get("docs") or [{}])[0]
    covers = [c for c in work.get("covers", []) if isinstance(c, int) and c > 0]
    return {
        "work_id": wid,
        "title": work.get("title"),
        "subtitle": work.get("subtitle"),
        "authors": [{"author_id": k, "name": n}
                    for k, n in zip(s.get("author_key", []), s.get("author_name", []))],
        "description": _text(work.get("description"), 2000),
        "first_publish_year": s.get("first_publish_year"),
        "first_publish_date": work.get("first_publish_date"),
        "subjects": work.get("subjects", [])[:25],
        "places": work.get("subject_places", [])[:10],
        "people": work.get("subject_people", [])[:10],
        "times": work.get("subject_times", [])[:10],
        "edition_count": s.get("edition_count"),
        "languages": s.get("language", []),
        "rating": {
            "average": _round(s.get("ratings_average")),
            "count": s.get("ratings_count", 0),
            "stars": {str(i): s.get(f"ratings_count_{i}", 0) for i in range(1, 6)},
        },
        "readers": {
            "want_to_read": s.get("want_to_read_count", 0),
            "currently_reading": s.get("currently_reading_count", 0),
            "already_read": s.get("already_read_count", 0),
        },
        "cover": COVER_URL.format(covers[0]) if covers else None,
        "url": f"{BASE_URL}/works/{wid}",
    }


async def get_editions(ctx, work_id: str, limit: int = 10, offset: int = 0) -> dict:
    """Ediciones de una obra (work_id, p. ej. OL893414W), paginadas con limit/offset. Devuelve el
    total y, por edición: edition_id, título, editorial, fecha, idiomas, páginas, ISBN-10/13 y url.
    El work_id sale de search_books (u otra búsqueda): no lo escribas de memoria."""
    wid = _norm_id(work_id, "W", "get_editions")
    data = await _get(ctx, f"/works/{wid}/editions.json", "get_editions",
                      {"limit": _clamp(limit, 1, 100), "offset": max(0, offset)})
    return {"total": data.get("size", 0), "offset": max(0, offset),
            "editions": [_edition(e) for e in data.get("entries", [])]}


async def get_by_isbn(ctx, isbn: str) -> dict:
    """Busca una edición por ISBN-10 o ISBN-13 (con o sin guiones). Devuelve la edición (editorial,
    fecha, páginas, idiomas, ISBN) con su work_id y los nombres de sus autores."""
    code = re.sub(r"[^0-9Xx]", "", isbn).upper()
    if len(code) not in (10, 13):
        raise RuntimeError(f"get_by_isbn: ISBN no válido ({isbn}); debe tener 10 o 13 dígitos")
    ed = await _get(ctx, f"/isbn/{code}.json", "get_by_isbn")
    out = _edition(ed)
    works = [w["key"].rsplit("/", 1)[-1] for w in ed.get("works", []) if "key" in w]
    out["work_id"] = works[0] if works else None
    authors = []
    for a in ed.get("authors", [])[:3]:
        aid = a.get("key", "").rsplit("/", 1)[-1]
        if aid:
            info = await _get(ctx, f"/authors/{aid}.json", "get_by_isbn")
            authors.append({"author_id": aid, "name": info.get("name")})
    out["authors"] = authors
    return out


async def search_authors(ctx, query: str, limit: int = 10) -> list[dict]:
    """Busca autores por nombre. Devuelve author_id, nombre, fechas de nacimiento y muerte, obra
    más conocida, número de obras y temas principales."""
    if len(query.strip()) < 3:
        raise RuntimeError("search_authors: la búsqueda necesita al menos 3 caracteres")
    data = await _get(ctx, "/search/authors.json", "search_authors",
                      {"q": query, "limit": _clamp(limit, 1, 100)})
    return [
        {
            "author_id": d.get("key"),
            "name": d.get("name"),
            "birth_date": d.get("birth_date"),
            "death_date": d.get("death_date"),
            "top_work": d.get("top_work"),
            "work_count": d.get("work_count"),
            "top_subjects": d.get("top_subjects", [])[:5],
            "url": f"{BASE_URL}/authors/{d.get('key')}",
        }
        for d in data.get("docs", [])
    ]


async def get_author(ctx, author_id: str, works_limit: int = 10, works_offset: int = 0) -> dict:
    """Ficha de un autor por su author_id (p. ej. OL79034A): nombre, fechas, biografía, enlaces y
    sus obras paginadas (works_limit/works_offset) con work_id y título.
    El author_id sale de search_authors: no lo escribas de memoria."""
    aid = _norm_id(author_id, "A", "get_author")
    a = await _get(ctx, f"/authors/{aid}.json", "get_author")
    w = await _get(ctx, f"/authors/{aid}/works.json", "get_author",
                   {"limit": _clamp(works_limit, 1, 100), "offset": max(0, works_offset)})
    return {
        "author_id": aid,
        "name": a.get("name"),
        "birth_date": a.get("birth_date"),
        "death_date": a.get("death_date"),
        "bio": _text(a.get("bio"), 2000),
        "alternate_names": a.get("alternate_names", [])[:5],
        "wikipedia": a.get("wikipedia"),
        "links": [{"title": l.get("title"), "url": l.get("url")} for l in a.get("links", [])],
        "work_count": w.get("size", 0),
        "works": [
            {"work_id": e["key"].rsplit("/", 1)[-1], "title": e.get("title"),
             "first_publish_date": e.get("first_publish_date")}
            for e in w.get("entries", []) if "key" in e
        ],
        "url": f"{BASE_URL}/authors/{aid}",
    }


async def browse_subject(ctx, subject: str, limit: int = 10, offset: int = 0) -> dict:
    """Obras de un tema o género (p. ej. "science fiction", "history", "cooking"), paginadas.
    Devuelve el nombre del tema, el total de obras y, por obra: work_id, título, autores, año,
    ediciones y portada."""
    slug = _slug(subject)
    if not slug:
        raise RuntimeError("browse_subject: tema vacío")
    data = await _get(ctx, f"/subjects/{slug}.json", "browse_subject",
                      {"limit": _clamp(limit, 1, 100), "offset": max(0, offset)})
    return {
        "subject": data.get("name"),
        "total": data.get("work_count", 0),
        "works": [
            {
                "work_id": w.get("key", "").rsplit("/", 1)[-1],
                "title": w.get("title"),
                "authors": [x.get("name") for x in w.get("authors", [])],
                "first_publish_year": w.get("first_publish_year"),
                "edition_count": w.get("edition_count"),
                "cover": COVER_URL.format(w["cover_id"]) if w.get("cover_id") else None,
            }
            for w in data.get("works", [])
        ],
    }


async def trending_books(ctx, period: str = "weekly", limit: int = 10) -> list[dict]:
    """Libros que son tendencia en Open Library. period: now, daily, weekly, monthly, yearly o
    forever. Devuelve work_id, título, autores, año, ediciones, portada y url."""
    if period not in PERIODS:
        raise RuntimeError(f"trending_books: period no válido ({period}); usa uno de {sorted(PERIODS)}")
    data = await _get(ctx, f"/trending/{period}.json", "trending_books",
                      {"limit": _clamp(limit, 1, 100)})
    return [_doc(d) for d in data.get("works", [])[: _clamp(limit, 1, 100)]]


# --- consultas complejas ------------------------------------------------------------------

async def advanced_search(
    ctx,
    query: str = "",
    subject: str = "",
    author: str = "",
    publisher: str = "",
    place: str = "",
    person: str = "",
    time_period: str = "",
    language: str = "",
    year_from: int = 0,
    year_to: int = 0,
    min_ratings: int = 0,
    min_rating: float = 0.0,
    ebook: str = "any",
    sort: str = "relevance",
    limit: int = 10,
    page: int = 1,
) -> dict:
    """Búsqueda combinada con todos los filtros a la vez: texto, tema, autor, editorial, lugar,
    personaje, época (time_period, p. ej. "20th century"), idioma (spa, eng...: obras con alguna
    edición en ese idioma; el título puede venir en el original), rango de años de
    primera publicación, mínimo de valoraciones (min_ratings), nota mínima 0-5 (min_rating),
    ebook (any; borrowable = préstamo gratis con cuenta o lectura libre; public = lectura libre
    sin cuenta) y orden (relevance, rating, new, old, editions,
    want_to_read, already_read...). Devuelve el total y las obras como search_books."""
    clauses = _filters("advanced_search", query, subject, author, language, ebook,
                       publisher=publisher, place=place, person=person, time=time_period)
    if year_from or year_to:
        clauses.append(f"first_publish_year:[{year_from or '*'} TO {year_to or '*'}]")
    if min_ratings > 0:
        clauses.append(f"ratings_count:[{int(min_ratings)} TO *]")
    if not clauses:
        raise RuntimeError("advanced_search: indica al menos un filtro")
    n = _clamp(limit, 1, 100)
    params = {"q": " AND ".join(clauses), "fields": SEARCH_FIELDS,
              # la API no filtra por nota media: se piden más y se filtran aquí
              "limit": 100 if min_rating > 0 else n, "page": max(1, page)}
    if sort and sort != "relevance":
        if sort not in SORTS:
            raise RuntimeError(f"advanced_search: sort no válido ({sort}); usa uno de {sorted(SORTS)}")
        params["sort"] = sort
    data = await _get(ctx, "/search.json", "advanced_search", params)
    docs = data.get("docs", [])
    if min_rating > 0:
        docs = [d for d in docs if (d.get("ratings_average") or 0) >= min_rating]
    out = {"total": data.get("numFound", 0), "page": max(1, page), "query": params["q"],
           "results": [_doc(d) for d in docs[:n]]}
    if min_rating > 0:
        out["note"] = ("total no tiene en cuenta min_rating: la nota mínima se aplica sobre los "
                       "100 primeros resultados de la página")
    return out


async def find_similar_books(
    ctx,
    work_id: str,
    limit: int = 10,
    exclude_same_author: bool = False,
    min_ratings: int = 20,
) -> dict:
    """Libros parecidos a una obra (work_id): cruza sus temas, lugares y personajes con el resto
    del catálogo. Los temas concretos (desiertos, ecología, mesías...) pesan más que los
    genéricos (ciencia ficción, premio Hugo...), y un tema común a pocas obras pesa más que uno
    que comparten casi todas. min_ratings descarta obras poco valoradas. Devuelve la obra de
    origen, los temas usados, los genéricos de bajo peso y, por libro, los temas en común, una
    puntuación de afinidad y el acceso al ebook.
    El work_id sale de search_books (u otra búsqueda): no lo escribas de memoria."""
    wid = _norm_id(work_id, "W", "find_similar_books")
    work = await _get(ctx, f"/works/{wid}.json", "find_similar_books")
    cleaned = _clean_subjects(work.get("subjects", []))
    specific = [v for v in cleaned if not _is_generic(v)][:10]
    generic = [v for v in cleaned if _is_generic(v)][:3]
    places = _clean_subjects(work.get("subject_places", []))[:4]
    people = _clean_subjects(work.get("subject_people", []))[:4]
    if not (specific or generic or places or people):
        raise RuntimeError("find_similar_books: la obra no tiene temas para comparar")
    # Los genéricos solo entran en la búsqueda si no hay bastantes temas concretos: si no,
    # los 100 resultados serían "la ciencia ficción mejor valorada" y no libros parecidos.
    query_subjects = specific if len(specific) >= 2 else specific + generic
    groups = []
    for field, vals in (("subject", query_subjects), ("place", places), ("person", people)):
        if vals:
            groups.append(f"{field}:(" + " OR ".join(_quote(v) for v in vals) + ")")
    q = "(" + " OR ".join(groups) + f") AND -key:{_quote('/works/' + wid)}"
    if min_ratings > 0:
        q += f" AND ratings_count:[{int(min_ratings)} TO *]"
    fields = SEARCH_FIELDS + ",subject,place,person"
    data = await _get(ctx, "/search.json", "find_similar_books",
                      {"q": q, "fields": fields, "limit": 100, "sort": "rating"})
    title = (work.get("title") or "").strip().lower()
    own_authors = {a.get("author", {}).get("key", "").rsplit("/", 1)[-1]
                   for a in work.get("authors", [])}
    wanted = {_norm(v): v for v in generic + specific + places + people}
    base = {**{_norm(v): GENERIC_WEIGHT for v in generic}, **{_norm(v): 1.0 for v in specific},
            **{_norm(v): 1.5 for v in places + people}}
    candidates = []
    for d in data.get("docs", []):
        if (d.get("title") or "").strip().lower() == title:
            continue   # otras ediciones u ómnibus de la misma obra
        if exclude_same_author and own_authors & set(d.get("author_key", [])):
            continue
        tags = {_norm(t) for t in d.get("subject", []) + d.get("place", []) + d.get("person", [])}
        candidates.append((d, [t for t in wanted if t in tags]))
    # Rareza de cada tema entre los candidatos: compartir un tema raro dice más que uno común.
    n = max(1, len(candidates))
    df = {t: sum(1 for _, keys in candidates if t in keys) for t in wanted}
    weights = {t: base[t] * math.log(1 + n / df[t]) for t in wanted if df[t]}
    concrete = {_norm(v) for v in specific + places + people}
    scored = []
    for d, shared_keys in candidates:
        if not shared_keys or (concrete and not concrete & set(shared_keys)):
            continue   # sin ningún tema concreto en común no es "parecido", solo del mismo género
        shared = [wanted[t] for t in shared_keys]
        score = sum(weights[t] for t in shared_keys) + (d.get("ratings_average") or 0) / 5
        item = _doc(d)
        item["shared"] = shared
        item["similarity"] = round(score, 2)
        scored.append(item)
    scored.sort(key=lambda x: x["similarity"], reverse=True)
    return {"source": {"work_id": wid, "title": work.get("title")},
            "matched_on": specific + places + people,
            "generic_low_weight": generic,
            "results": scored[: _clamp(limit, 1, 50)]}


async def subject_overview(ctx, subject: str, year_from: int = 0, year_to: int = 0) -> dict:
    """Panorama de un tema o género (p. ej. "science fiction"), opcionalmente limitado a obras
    publicadas entre year_from y year_to: total de obras y ebooks, autores principales, temas
    relacionados, lugares, personajes, épocas, editoriales, idiomas, obras más destacadas y
    publicaciones por década."""
    slug = _slug(subject)
    if not slug:
        raise RuntimeError("subject_overview: tema vacío")
    params: dict = {"details": "true", "limit": 5}
    if year_from or year_to:
        params["published_in"] = f"{year_from or 1}-{year_to or 9999}"
    d = await _get(ctx, f"/subjects/{slug}.json", "subject_overview", params)
    if not d.get("work_count"):
        return {"subject": d.get("name") or subject, "total_works": 0,
                "note": "tema sin obras; prueba con otro nombre (en inglés suele haber más)"}
    lo, hi = max(year_from, 1450), year_to or 9999   # antes de la imprenta: datos erróneos
    decades: dict[int, int] = {}
    for entry in d.get("publishing_history", []):
        if isinstance(entry, list) and len(entry) == 2 and isinstance(entry[0], int):
            if lo <= entry[0] <= hi:
                decades[entry[0] // 10 * 10] = decades.get(entry[0] // 10 * 10, 0) + entry[1]
    own = _norm(d.get("name") or subject)

    def top(key: str, n: int = 10, with_id: bool = False) -> list[dict]:
        out = []
        for x in d.get(key, []):
            if len(out) >= n:
                break
            if key == "subjects" and (_norm(x.get("name", "")) == own
                                      or not _clean_subjects([x.get("name", "")])):
                continue
            item = {"name": x.get("name"), "count": x.get("count")}
            if with_id:
                item["id"] = x.get("key", "").rsplit("/", 1)[-1]
            out.append(item)
        return out

    return {
        "subject": d.get("name"),
        "total_works": d.get("work_count"),
        "ebooks": d.get("ebook_count"),
        "top_authors": top("authors", with_id=True),
        "related_subjects": top("subjects"),
        "places": top("places"),
        "people": top("people"),
        "times": top("times"),
        "publishers": top("publishers"),
        "languages": top("languages"),
        "top_works": [
            {"work_id": w.get("key", "").rsplit("/", 1)[-1], "title": w.get("title"),
             "authors": [a.get("name") for a in w.get("authors", [])],
             "first_publish_year": w.get("first_publish_year")}
            for w in d.get("works", [])
        ],
        "editions_per_decade": {str(k): v for k, v in sorted(decades.items())},
    }


async def compare_books(ctx, work_ids: list[str]) -> dict:
    """Compara de 2 a 5 obras (work_ids) lado a lado: nota media y reparto de estrellas, número
    de valoraciones, lectores, ediciones, año e idiomas, con el ganador de cada métrica y los
    temas que comparten.
    El work_id sale de search_books (u otra búsqueda): no lo escribas de memoria."""
    ids = list(dict.fromkeys(_norm_id(w, "W", "compare_books") for w in work_ids))
    if not 2 <= len(ids) <= 5:
        raise RuntimeError("compare_books: indica entre 2 y 5 work_ids distintos")
    q = "key:(" + " OR ".join(_quote(f"/works/{i}") for i in ids) + ")"
    fields = ("key,title,author_name,first_publish_year,edition_count,language,subject,"
              "ratings_average,ratings_count,ratings_count_1,ratings_count_2,ratings_count_3,"
              "ratings_count_4,ratings_count_5,want_to_read_count,currently_reading_count,"
              "already_read_count")
    data = await _get(ctx, "/search.json", "compare_books", {"q": q, "fields": fields, "limit": 10})
    by_id = {d.get("key", "").rsplit("/", 1)[-1]: d for d in data.get("docs", [])}
    books, subject_sets = [], []
    for i in ids:
        d = by_id.get(i)
        if not d:
            continue
        books.append({
            "work_id": i,
            "title": d.get("title"),
            "authors": d.get("author_name", []),
            "first_publish_year": d.get("first_publish_year"),
            "edition_count": d.get("edition_count", 0),
            "languages": len(d.get("language", [])),
            "rating": _round(d.get("ratings_average")),
            "ratings_count": d.get("ratings_count", 0),
            "stars": {str(s): d.get(f"ratings_count_{s}", 0) for s in range(1, 6)},
            "want_to_read": d.get("want_to_read_count", 0),
            "currently_reading": d.get("currently_reading_count", 0),
            "already_read": d.get("already_read_count", 0),
        })
        subject_sets.append({s.lower(): s for s in _clean_subjects(d.get("subject", []))})
    if len(books) < 2:
        raise RuntimeError(f"compare_books: solo se encontraron {len(books)} de {len(ids)} obras")
    leaders = {}
    for metric in ("rating", "ratings_count", "want_to_read", "already_read", "edition_count",
                   "languages"):
        best = max(books, key=lambda b: b[metric] or 0)
        leaders[metric] = best["title"]
    oldest = min((b for b in books if b["first_publish_year"]), default=None,
                 key=lambda b: b["first_publish_year"])
    if oldest:
        leaders["oldest"] = oldest["title"]
    common = set(subject_sets[0]).intersection(*subject_sets[1:])
    return {
        "books": books,
        "leaders": leaders,
        "common_subjects": sorted(subject_sets[0][s] for s in common)[:20],
        "not_found": [i for i in ids if i not in by_id],
    }


async def find_free_ebooks(
    ctx,
    query: str = "",
    subject: str = "",
    author: str = "",
    language: str = "",
    limit: int = 10,
    page: int = 1,
) -> dict:
    """Libros de lectura libre en el Internet Archive (sin préstamo ni cuenta), filtrando por
    texto (todas las palabras deben aparecer), tema, autor o idioma (spa, eng...). Lectura libre
    no significa siempre dominio público: también hay obras con licencia abierta (Creative
    Commons) que su autor permite leer gratis; dilo así al usuario. Si texto y tema juntos no
    dan nada, repite sin el tema y lo indica en note. Devuelve el total y, por libro, los datos
    de search_books más read_url (enlace directo para leerlo)."""
    clauses = _filters("find_free_ebooks", query, subject, author, language, "public")
    if len(clauses) < 2:
        raise RuntimeError("find_free_ebooks: indica query, subject, author o language")
    fields = SEARCH_FIELDS + ",ia,lending_identifier_s"
    params = {"q": " AND ".join(clauses), "fields": fields,
              "limit": _clamp(limit, 1, 100), "page": max(1, page)}
    data = await _get(ctx, "/search.json", "find_free_ebooks", params)
    note = None
    if not data.get("numFound") and query.strip() and subject.strip():
        clauses = _filters("find_free_ebooks", query, "", author, language, "public")
        params["q"] = " AND ".join(clauses)
        data = await _get(ctx, "/search.json", "find_free_ebooks", params)
        note = f"sin resultados con el tema {subject!r}; se muestran sin filtrar por tema"
    results = []
    for d in data.get("docs", []):
        item = _doc(d)
        ia = d.get("lending_identifier_s") or (d.get("ia") or [None])[0]
        item["read_url"] = f"https://archive.org/details/{ia}" if ia else item["url"]
        results.append(item)
    out = {"total": data.get("numFound", 0), "page": max(1, page), "results": results}
    if note:
        out["note"] = note
    return out


async def author_timeline(ctx, author_id: str, limit: int = 50, min_editions: int = 1) -> dict:
    """Bibliografía de un autor (author_id, p. ej. OL79034A) en orden cronológico, sin títulos
    duplicados, con año, ediciones, nota y lectores de cada obra. min_editions oculta obras
    menores (traducciones sueltas, recopilatorios). Las obras sin año van al final.
    El author_id sale de search_authors: no lo escribas de memoria."""
    aid = _norm_id(author_id, "A", "author_timeline")
    fields = SEARCH_FIELDS + ",first_sentence"
    docs, page = [], 1
    while page <= 5:   # hasta 500 obras
        data = await _get(ctx, "/search.json", "author_timeline",
                          {"q": f"author_key:{aid}", "fields": fields, "sort": "old",
                           "limit": 100, "page": page})
        batch = data.get("docs", [])
        docs += batch
        if len(batch) < 100:
            break
        page += 1
    if not docs:
        raise RuntimeError(f"author_timeline: no hay obras para {aid}")
    author = await _get(ctx, f"/authors/{aid}.json", "author_timeline")
    born = re.search(r"\d{4}", str(author.get("birth_date") or ""))
    born_year = int(born.group(0)) if born else 0
    best: dict[str, dict] = {}
    for d in docs:
        if (d.get("edition_count") or 0) < min_editions:
            continue
        t = re.sub(r"^(the|a|an|el|la|los|las|le|les|der|die|das) ", "", _norm(d.get("title") or ""))
        if t not in best or (d.get("edition_count") or 0) > (best[t].get("edition_count") or 0):
            best[t] = d
    timeline = []
    for d in best.values():
        item = {k: v for k, v in _doc(d).items() if k not in ("authors", "isbn", "cover")}
        year = item["first_publish_year"]
        if year and born_year and year < born_year:   # error de datos de Open Library
            item["first_publish_year"] = None
            item["year_doubtful"] = year
        timeline.append(item)
    timeline.sort(key=lambda x: (x["first_publish_year"] is None, x["first_publish_year"] or 0))
    n = _clamp(limit, 1, 500)
    return {
        "author_id": aid,
        "name": author.get("name"),
        "birth_date": author.get("birth_date"),
        "death_date": author.get("death_date"),
        "total_works": len(docs),
        "shown": min(len(timeline), n),
        "timeline": timeline[:n],
    }


# --- auxiliares ---------------------------------------------------------------------------

NOISE_SUBJECTS = {
    "fiction", "fiction, general", "general", "large type books", "accessible book",
    "protected daisy", "in library", "lending library", "new york times bestseller",
    "new york times reviewed", "open library staff picks", "romans, nouvelles", "ficción",
    "long now manual for civilization", "literature", "english literature",
    "american literature", "novela", "roman", "juvenile fiction", "translations into english",
}


def _clean_subjects(values: list[str]) -> list[str]:
    """Quita etiquetas que no describen el contenido (nyt:, award:, "Fiction"...)."""
    out = []
    for v in values:
        if not isinstance(v, str) or ":" in v or v.strip().lower() in NOISE_SUBJECTS:
            continue
        out.append(v.strip())
    return list(dict.fromkeys(out))


def _norm(text: str) -> str:
    """Normaliza para comparar: minúsculas y sin puntuación ("Science-fiction" = "science fiction")."""
    return re.sub(r"[\W_]+", " ", text.lower()).strip()


def _is_generic(subject: str) -> bool:
    return _norm(subject) in GENERIC_SUBJECTS


def _text_clause(query: str) -> str:
    """Texto libre con todas las palabras obligatorias ("space viking" → space AND viking).

    Sin esto la API devuelve obras con cualquiera de las palabras (Shakespeare para "space
    viking"). Si la consulta ya trae sintaxis de búsqueda (comillas, campo:, AND/OR/NOT,
    paréntesis), se respeta tal cual.
    """
    q = query.strip()
    if re.search(r'[":()]|\b(AND|OR|NOT)\b', q):
        return f"({q})"
    words = re.findall(r"[\w']+", q)
    return "(" + " AND ".join(words) + ")" if words else f"({q})"


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _filters(fn: str, query: str, subject: str, author: str, language: str, ebook: str,
             **extra: str) -> list[str]:
    clauses = []
    if query.strip():
        clauses.append(_text_clause(query))
    for field, value in (("subject", subject), ("author_name", author), *extra.items()):
        if value.strip():
            clauses.append(f"{field}:{_quote(value.strip())}")
    if language.strip():
        if not re.fullmatch(r"[a-zA-Z]{3}", language.strip()):
            raise RuntimeError(f"{fn}: language debe ser un código de 3 letras (spa, eng, fre...)")
        clauses.append(f"language:{language.strip().lower()}")
    if ebook == "public":
        clauses.append("ebook_access:public")
    elif ebook == "borrowable":
        clauses.append("(ebook_access:borrowable OR ebook_access:public)")
    elif ebook != "any":
        raise RuntimeError(f"{fn}: ebook debe ser any, borrowable o public")
    return clauses


async def _get(ctx, path: str, fn: str, params: dict | None = None) -> dict:
    r = await ctx.request.get(f"{BASE_URL}{path}", params=params or {}, headers=HEADERS)
    if r.status == 404:
        raise RuntimeError(f"{fn}: no encontrado en Open Library (HTTP 404)")
    if r.status == 422:
        raise RuntimeError(f"{fn}: parámetros no válidos (HTTP 422)")
    if r.status == 429:
        raise RuntimeError(f"{fn}: límite de peticiones superado (HTTP 429); espera y reintenta")
    if r.status >= 400:
        raise RuntimeError(f"{fn}: HTTP {r.status}")
    try:
        return await r.json()
    except Exception:
        raise RuntimeError(f"{fn}: la respuesta no es JSON") from None


def _doc(d: dict) -> dict:
    wid = d.get("key", "").rsplit("/", 1)[-1]
    return {
        "work_id": wid,
        "title": d.get("title"),
        "authors": d.get("author_name", []),
        "first_publish_year": d.get("first_publish_year"),
        "edition_count": d.get("edition_count"),
        "rating": _round(d.get("ratings_average")),
        "ratings_count": d.get("ratings_count"),
        "want_to_read": d.get("want_to_read_count"),
        "already_read": d.get("already_read_count"),
        "isbn": [i for i in d.get("isbn", []) if len(i) == 13][:3],
        "ebook_access": d.get("ebook_access"),
        "access": ACCESS_LABELS.get(d.get("ebook_access") or "no_ebook"),
        "cover": COVER_URL.format(d["cover_i"]) if d.get("cover_i") else None,
        "url": f"{BASE_URL}/works/{wid}",
    }


def _edition(e: dict) -> dict:
    eid = e.get("key", "").rsplit("/", 1)[-1]
    return {
        "edition_id": eid,
        "title": e.get("title"),
        "subtitle": e.get("subtitle"),
        "publishers": e.get("publishers", []),
        "publish_date": e.get("publish_date"),
        "languages": [l.get("key", "").rsplit("/", 1)[-1] for l in e.get("languages", [])],
        "pages": e.get("number_of_pages"),
        "isbn_13": e.get("isbn_13", []),
        "isbn_10": e.get("isbn_10", []),
        "url": f"{BASE_URL}/books/{eid}",
    }


def _norm_id(value: str, suffix: str, fn: str) -> str:
    m = re.search(rf"OL\d+{suffix}", value.strip(), re.IGNORECASE)
    if not m:
        kind = {"W": "work_id (OL...W)", "A": "author_id (OL...A)"}[suffix]
        raise RuntimeError(f"{fn}: se esperaba un {kind}, recibido {value!r}")
    return m.group(0).upper()


def _slug(subject: str) -> str:
    return re.sub(r"\s+", "_", subject.strip().lower())


def _text(value, max_len: int) -> str | None:
    if isinstance(value, dict):
        value = value.get("value")
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if len(value) <= max_len else value[:max_len].rstrip() + "…"


def _round(x) -> float | None:
    return round(x, 2) if isinstance(x, (int, float)) and x else None


def _clamp(n: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(n)))
