"""Internet collection, against a small local imitation of the websites."""

import io
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from image_matcher import engine
from image_matcher.data_collection import web_source
from image_matcher.data_collection.web_source import collect_web_pictures, web_address
from image_matcher.errors import CandidateSourceError, ImageMatcherError
from synthetic import make_avatar, make_scene


def png(seed, size=(200, 260)):
    file = io.BytesIO()
    make_scene(seed, size).save(file, "PNG")
    return file.getvalue()


class Site:
    """Answers from ``pages``: path to (status, type, body, headers) or a function."""

    def __init__(self):
        self.pages = {}
        self.requests = []
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                parts = urlsplit(self.path)
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                site.requests.append((parts.path, query, self.headers["User-Agent"]))
                reply = site.pages.get(parts.path, (404, "text/plain", b"", {}))
                status, kind, body, headers = reply(query) if callable(reply) else reply
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def picture(self, path, seed, size=(200, 260)):
        self.pages[path] = (200, "image/png", png(seed, size), {})
        return self.url + path

    def html(self, path, text):
        self.pages[path] = (200, "text/html; charset=utf-8", text.encode(), {})
        return self.url + path

    def json(self, path, answer):
        def reply(query):
            data = answer(query) if callable(answer) else answer
            return 200, "application/json", json.dumps(data).encode(), {}

        self.pages[path] = reply


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    site = Site()
    monkeypatch.setattr(web_source, "_WIKIPEDIA", f"{site.url}/wikipedia")
    monkeypatch.setattr(web_source, "_COMMONS", f"{site.url}/commons")
    monkeypatch.setattr(web_source, "_OPENVERSE", f"{site.url}/openverse")
    monkeypatch.setattr(web_source, "_OPENVERSE_PAUSE_SECONDS", 0)
    yield site
    site.server.shutdown()
    site.server.server_close()


@pytest.fixture
def three_sources(site):
    article = {
        "title": "Tower",
        "index": 1,
        "thumbnail": {"source": site.picture("/w1.png", 1)},
        "fullurl": "https://en.wikipedia.org/wiki/Tower",
    }
    site.json(
        "/wikipedia", {"query": {"pages": [{"title": "No picture", "index": 2}, article]}}
    )

    def commons(query):
        first = int(query.get("gsroffset", 0))
        pages = [
            {
                "title": f"File:Tower {n}.png",
                "index": n,
                "imageinfo": [
                    {
                        "thumburl": site.picture(f"/c{n}.png", 10 + n),
                        "descriptionurl": f"https://commons.wikimedia.org/wiki/{n}",
                    }
                ],
            }
            for n in (first + 2, first + 1)  # the real answers are not in order either
        ]
        more = {"continue": {"gsroffset": 2, "continue": "-"}} if first == 0 else {}
        return {"query": {"pages": pages}} | more

    site.json("/commons", commons)
    site.json(
        "/openverse",
        lambda query: {
            "page_count": 2,
            "results": [
                {
                    "url": site.picture(f"/o{query['page']}.png", 20 + int(query["page"])),
                    "title": None,
                    "foreign_landing_url": "https://example.org/photo",
                }
            ],
        },
    )
    return site


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Eiffel Tower", None),
        ("tower", None),
        ("St. Peter", None),
        ("3.5", None),
        ("https://example.com/a?b=1", "https://example.com/a?b=1"),
        (" example.com ", "https://example.com"),
        ("www.example.co.uk/gallery/1", "https://www.example.co.uk/gallery/1"),
    ],
)
def test_address_or_words(text, expected):
    assert web_address(text) == expected


def test_words_search_every_source(three_sources, tmp_path):
    batch = collect_web_pictures("tower", tmp_path / "pictures")
    assert [c.label for c in batch.candidates] == [
        "Tower", "Tower 1", "untitled", "Tower 2", "untitled", "Tower 3", "Tower 4",
    ]  # fmt: skip
    assert batch.problems == []
    assert batch.candidates[0].profile_url == "https://en.wikipedia.org/wiki/Tower"
    assert len({c.image_path for c in batch.candidates}) == 7
    assert all(c.image_path.is_file() for c in batch.candidates)
    assert {agent for *_, agent in three_sources.requests} == {web_source.USER_AGENT}


def test_limit_takes_from_every_source(three_sources, tmp_path):
    batch = collect_web_pictures("tower", tmp_path, limit=3)
    assert [c.label for c in batch.candidates] == ["Tower", "Tower 1", "untitled"]


def test_no_more_results_are_requested_than_used(three_sources, tmp_path):
    collect_web_pictures("tower", tmp_path, limit=6)
    asked = [path for path, *_ in three_sources.requests]
    assert asked.count("/commons") == 2  # two results on each page, three used
    three_sources.requests.clear()
    collect_web_pictures("tower", tmp_path, limit=5)
    asked = [path for path, *_ in three_sources.requests]
    assert asked.count("/commons") == asked.count("/wikipedia") == 1


def test_one_broken_source_does_not_stop_the_others(three_sources, tmp_path):
    del three_sources.pages["/openverse"]
    three_sources.json("/wikipedia", {"error": {"code": "badvalue"}})
    assert len(collect_web_pictures("tower", tmp_path).candidates) == 4


def test_all_sources_broken_or_empty(site, tmp_path):
    with pytest.raises(CandidateSourceError, match="did not work"):
        collect_web_pictures("tower", tmp_path)
    for path in ("/wikipedia", "/commons", "/openverse"):
        site.json(path, {})
    with pytest.raises(CandidateSourceError, match="No pictures were found"):
        collect_web_pictures("tower", tmp_path)


def test_busy_servers_are_asked_again(site, tmp_path):
    picture = png(1)
    answers = [
        (429, "text/plain", b"", {"Retry-After": "0.01"}),
        (200, "image/png", picture, {}),
    ]
    site.pages["/a.png"] = lambda _: answers.pop(0)
    page = site.html("/page", '<img src="a.png">')
    batch = collect_web_pictures(page, tmp_path)
    assert batch.candidates[0].image_path.read_bytes() == picture


def test_busy_search_is_asked_again(three_sources, tmp_path, monkeypatch):
    monkeypatch.setattr(web_source, "_FIRST_WAIT_SECONDS", 0.001)
    ready = three_sources.pages["/commons"]
    busy = json.dumps({"error": {"code": "cirrussearch-too-busy-error"}}).encode()
    answers = [(200, "application/json", busy, {})] * 3
    three_sources.pages["/commons"] = lambda q: answers.pop() if answers else ready(q)
    assert len(collect_web_pictures("tower", tmp_path).candidates) == 7


@pytest.mark.parametrize(
    ("srcset", "expected"),
    [
        ("a.jpg 1x, b.jpg 2x", "b.jpg"),
        ("a.jpg 300w, b.jpg 1200w, c.jpg 8000w", "b.jpg"),
        ("a.jpg 300w, b.jpg 600w", "b.jpg"),
        ("a.jpg", "a.jpg"),
        ("a.jpg broken", "a.jpg"),
        ("", ""),
    ],
)
def test_copy_chosen_from_a_srcset(srcset, expected):
    assert web_source._best_copy(srcset) == expected


def test_shared_wikimedia_pictures_count_once():
    base = "https://upload.wikimedia.org/wikipedia/commons"
    keys = {
        web_source._picture_key(f"{base}/a/a8/Tour%2C_1.jpg"),
        web_source._picture_key(
            "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a8/Tour,_1.jpg"
            "/960px-Tour,_1.jpg?utm_source=x"
        ),
    }
    assert keys == {"Tour,_1.jpg"}


def test_every_kind_of_picture_on_a_page(site, tmp_path):
    for number in range(1, 9):
        site.picture(f"/img/{number}.png", number)
    site.picture("/img/icon.png", 9, (16, 16))
    page = site.html(
        "/page.html",
        """
        <base href="/img/">
        <meta property="og:image" content="1.png">
        <img src="small.png" srcset="tiny.png 100w, 2.png 900w" alt=" A bridge ">
        <img src="data:image/gif;base64,R0lGOD" data-src="3.png">
        <picture><source srcset="4.png 1x"></picture>
        <a href="5.png">full size</a> <a href="/wiki/File:Other.png">about</a>
        <div style="background: url('6.png')"></div>
        <video poster="7.png"></video>
        <img src="8.png#part"><img src="8.png"><img src="logo.svg"><img src="icon.png">
        <img src="http://[broken"><img>
        """,
    )
    batch = collect_web_pictures(page, tmp_path)
    assert [c.label for c in batch.candidates] == [
        "1", "A bridge", "3", "4", "5", "6", "7", "8",
    ]  # fmt: skip
    assert batch.problems == []
    assert batch.candidates[0].profile_url == page
    assert len(list(tmp_path.iterdir())) == 8  # the icon was removed


def test_address_of_a_picture(site, tmp_path):
    batch = collect_web_pictures(site.picture("/photo.png", 1), tmp_path)
    assert [c.label for c in batch.candidates] == ["photo"]


def test_failed_downloads_are_reported(site, tmp_path):
    site.picture("/a.png", 1)
    page = site.html("/page", '<img src="a.png"><img src="gone.png">')
    batch = collect_web_pictures(page, tmp_path)
    assert len(batch.candidates) == 1
    assert "HTTP 404" in batch.problems[0]


@pytest.mark.parametrize(
    ("path", "message"),
    [("/empty", "No pictures"), ("/file", "not a web page"), ("/missing", "HTTP 404")],
)
def test_unusable_pages(site, tmp_path, path, message):
    site.html("/empty", "<p>Nothing here</p>")
    site.pages["/file"] = (200, "application/pdf", b"%PDF", {})
    with pytest.raises(CandidateSourceError, match=message):
        collect_web_pictures(site.url + path, tmp_path)


def test_unreachable_and_refused_addresses(tmp_path):
    with pytest.raises(CandidateSourceError, match="Could not read"):
        collect_web_pictures("http://127.0.0.1:9/", tmp_path)
    with pytest.raises(CandidateSourceError, match="Instagram"):
        collect_web_pictures("instagram.com/someone", tmp_path)
    with pytest.raises(CandidateSourceError, match="Enter words"):
        collect_web_pictures("  ", tmp_path)


def test_stop_while_downloading(site, tmp_path):
    cancel = threading.Event()
    for number in range(20):
        site.picture(f"/{number}.png", number)
    page = site.html("/page", "".join(f'<img src="{n}.png">' for n in range(20)))

    def on_status(message):
        if message.startswith("Downloading"):
            cancel.set()

    with pytest.raises(CandidateSourceError, match="cancelled"):
        collect_web_pictures(page, tmp_path, cancel=cancel, on_status=on_status)
    assert len(site.requests) < 20


def test_whole_search_from_a_page(site, tmp_path):
    for number in range(12):
        site.picture(f"/{number}.png", number, (300, 400))
    page = site.html("/page", "".join(f'<img src="{n}.png">' for n in range(12)))
    target = tmp_path / "target.png"
    make_avatar(make_scene(4, (300, 400))).save(target)
    request = engine.SearchRequest(target, None, tmp_path / "out", web_search=page)
    summary = engine.search(request, logging.NullHandler())
    assert summary.processed == 12
    assert summary.shortlisted[0].candidate.label == "4"
    assert page in (summary.run_dir / "ranked.csv").read_text(encoding="utf-8-sig")


def test_only_one_collection_at_a_time(tmp_path):
    target = tmp_path / "target.png"
    make_scene(1).save(target)
    request = engine.SearchRequest(
        target, None, tmp_path, profile_link="instagram.com/a", web_search="tower"
    )
    with pytest.raises(ImageMatcherError, match="not both"):
        engine.search(request, logging.NullHandler())
