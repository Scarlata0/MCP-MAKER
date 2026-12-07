import json

from mcp_maker.recorder import REDACTED, build_record, redact_post_data, redact_url, sanitize_headers


def test_headers_drop_cookies_and_auth():
    h = sanitize_headers({
        "Cookie": "a=b", "Authorization": "Bearer x", "Set-Cookie": "c=d",
        "X-CSRF-Token": "abc", "Accept": "application/json", ":authority": "x",
    })
    assert h == {"x-csrf-token": REDACTED, "accept": "application/json"}


def test_post_data_form_and_json_redacted():
    form = redact_post_data("user=ana&password=secreto&q=dune", "application/x-www-form-urlencoded")
    assert "secreto" not in form and "q=dune" in form and "user=ana" in form
    js = json.loads(redact_post_data('{"q": "dune", "auth": {"token": "t"}, "items": [{"csrf": 1}]}', "application/json"))
    assert js == {"q": "dune", "auth": REDACTED, "items": [{"csrf": REDACTED}]}
    assert redact_post_data(None) is None


def test_url_query_redacted():
    url = redact_url("https://x.test/api?q=dune&api_key=SECRET&page=2")
    assert "SECRET" not in url and "q=dune" in url and "page=2" in url
    assert redact_url("https://x.test/a") == "https://x.test/a"


def test_build_record_matches_contract():
    rec = build_record(
        task="search_film", method="GET", url="https://x.test/s?q=a", req_headers={"cookie": "x"},
        post_data=None, status=200, content_type="application/json", body="x" * 30_000,
        resource_type="fetch", ts=1.0,
    )
    assert set(rec) == {"ts", "task", "method", "url", "req_headers", "post_data", "status",
                        "content_type", "body", "resource_type"}
    assert rec["req_headers"] == {} and len(rec["body"]) == 20_000
    img = build_record(task="t", method="GET", url="https://x.test/i.png", req_headers={},
                       post_data=None, status=200, content_type="image/png", body="bin",
                       resource_type="document")
    assert img["body"] is None
