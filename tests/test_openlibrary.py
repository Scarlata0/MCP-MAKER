"""sites/openlibrary.py sin red: una API falsa en memoria responde a ctx.request.get."""

import asyncio
import inspect

import pytest

from mcp_maker.runtime import public_functions, validate_module
from sites import openlibrary as ol


class FakeResponse:
    def __init__(self, data, status=200):
        self.status = status
        self._data = data

    async def json(self):
        return self._data


class FakeRequest:
    """Guarda las peticiones y responde con `handler(path, params)`."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    async def get(self, url, params=None, headers=None):
        path = url.removeprefix(ol.BASE_URL)
        self.calls.append((path, dict(params or {})))
        return FakeResponse(self.handler(path, params or {}))


class FakeCtx:
    def __init__(self, handler):
        self.request = FakeRequest(handler)


def run(coro):
    return asyncio.run(coro)


def test_module_is_valid():
    assert validate_module(ol) == []


def test_text_clause_requires_every_word():
    assert ol._text_clause("space viking") == "(space AND viking)"
    assert ol._text_clause("  dune ") == "(dune)"
    # la sintaxis de búsqueda se respeta tal cual
    assert ol._text_clause('"galactic empire"') == '("galactic empire")'
    assert ol._text_clause("dune OR arrakis") == "(dune OR arrakis)"
    assert ol._text_clause("title:dune") == "(title:dune)"


def test_tools_with_ids_say_where_the_id_comes_from():
    funcs = public_functions(ol)
    for name, fn in funcs.items():
        params = inspect.signature(fn).parameters
        doc = fn.__doc__ or ""
        if "work_id" in params or "work_ids" in params:
            assert "search_books" in doc, name
        if "author_id" in params:
            assert "search_authors" in doc, name


def test_doc_explains_ebook_access():
    assert "licencia abierta" in ol._doc({"key": "/works/OL1W", "ebook_access": "public"})["access"]
    assert "préstamo" in ol._doc({"key": "/works/OL1W", "ebook_access": "borrowable"})["access"]
    assert "discapacidad" in ol._doc({"key": "/works/OL1W", "ebook_access": "printdisabled"})["access"]
    assert ol._doc({"key": "/works/OL1W"})["access"] == ol.ACCESS_LABELS["no_ebook"]


def test_find_free_ebooks_needs_all_words():
    ctx = FakeCtx(lambda path, params: {"numFound": 1, "docs": [
        {"key": "/works/OL1W", "title": "Space Viking", "ebook_access": "public", "ia": ["sv"]}]})
    out = run(ol.find_free_ebooks(ctx, query="space viking"))
    q = ctx.request.calls[0][1]["q"]
    assert "(space AND viking)" in q and "ebook_access:public" in q
    assert out["results"][0]["read_url"] == "https://archive.org/details/sv"
    assert "note" not in out


def test_find_free_ebooks_retries_without_subject():
    def handler(path, params):
        if "subject:" in params["q"]:
            return {"numFound": 0, "docs": []}
        return {"numFound": 1, "docs": [{"key": "/works/OL2W", "title": "Space Viking"}]}

    ctx = FakeCtx(handler)
    out = run(ol.find_free_ebooks(ctx, query="galactic empire", subject="science fiction"))
    assert len(ctx.request.calls) == 2
    assert "subject:" not in ctx.request.calls[1][1]["q"]
    assert out["total"] == 1 and "science fiction" in out["note"]


DUNE = {
    "title": "Dune",
    "authors": [{"author": {"key": "/authors/OL79034A"}}],
    "subjects": ["Science fiction", "Hugo Award Winner", "American science fiction",
                 "Deserts", "Ecology", "Messiahs", "nyt:bestseller"],
    "subject_places": ["Arrakis"],
}


def similar_handler(docs):
    def handler(path, params):
        if path.startswith("/works/"):
            return DUNE
        return {"numFound": len(docs), "docs": docs}
    return handler


def test_find_similar_books_skips_generic_subjects_in_query():
    ctx = FakeCtx(similar_handler([]))
    out = run(ol.find_similar_books(ctx, work_id="OL893414W"))
    q = ctx.request.calls[1][1]["q"]
    assert '"Deserts"' in q and '"Arrakis"' in q
    assert "Science fiction" not in q and "Hugo" not in q
    assert set(out["generic_low_weight"]) == {"Science fiction", "Hugo Award Winner",
                                               "American science fiction"}
    assert "Deserts" in out["matched_on"]


def test_find_similar_books_ranks_specific_over_generic():
    generic_only = {"key": "/works/OL10W", "title": "Hitchhiker", "ratings_average": 5.0,
                    "subject": ["Science fiction", "Hugo Award Winner", "American science fiction"]}
    themed = {"key": "/works/OL11W", "title": "Desert Planet", "ratings_average": 3.5,
              "subject": ["Science fiction", "Deserts", "Ecology"]}
    one_theme = {"key": "/works/OL12W", "title": "Some Ecology", "ratings_average": 4.5,
                 "subject": ["Science fiction", "Hugo Award Winner", "Ecology"]}
    same_title = {"key": "/works/OL13W", "title": "Dune", "subject": ["Deserts"]}
    ctx = FakeCtx(similar_handler([generic_only, themed, one_theme, same_title]))
    out = run(ol.find_similar_books(ctx, work_id="OL893414W"))
    titles = [r["title"] for r in out["results"]]
    # sin ningún tema concreto en común no cuenta como parecido, aunque tenga mejor nota
    assert "Hitchhiker" not in titles and "Dune" not in titles
    assert titles == ["Desert Planet", "Some Ecology"]


def test_find_similar_books_uses_generic_when_nothing_else():
    work = {"title": "X", "subjects": ["Science fiction", "Fantasy"]}

    def handler(path, params):
        if path.startswith("/works/"):
            return work
        return {"numFound": 1, "docs": [{"key": "/works/OL5W", "title": "Y",
                                         "subject": ["Science fiction"]}]}

    ctx = FakeCtx(handler)
    out = run(ol.find_similar_books(ctx, work_id="OL1W"))
    assert "Science fiction" in ctx.request.calls[1][1]["q"]
    assert [r["title"] for r in out["results"]] == ["Y"]


def test_bad_work_id_fails_fast():
    ctx = FakeCtx(lambda path, params: {})
    with pytest.raises(RuntimeError, match="work_id"):
        run(ol.get_book(ctx, work_id="dune"))
    assert ctx.request.calls == []
