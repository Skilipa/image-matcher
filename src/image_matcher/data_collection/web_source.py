"""Collect pictures from the internet: by words, or from one web page.

Words are searched on Wikipedia, Wikimedia Commons and Openverse, which all offer a
public search without an account. An address is opened once and its pictures are
read; other pages it links to are not visited.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urldefrag, urljoin, urlsplit

import requests
from PIL import Image

from image_matcher.data_collection.image_downloader import (
    TooManyRequestsError,
    download_image,
    retry_after_seconds,
)
from image_matcher.data_collection.profile_source import IMAGE_SUFFIXES
from image_matcher.errors import CandidateSourceError
from image_matcher.models import CandidateBatch, CandidateProfile

logger = logging.getLogger(__name__)

StatusCallback = Callable[[str], None]

DEFAULT_PICTURES = 100
"""How many pictures a word search downloads when no limit is chosen."""
MAX_PAGE_PICTURES = 500

USER_AGENT = "ImageMatcher/1.0 (https://github.com/Skilipa/image-matcher)"
"""Wikimedia refuses programs that do not say what they are."""

_WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
_COMMONS = "https://commons.wikimedia.org/w/api.php"
_OPENVERSE = "https://api.openverse.org/v1/images/"
_WIKIMEDIA_BATCH = 50
_OPENVERSE_BATCH = 20  # the most it allows without an account
_OPENVERSE_MAX_PAGES = 12
_OPENVERSE_PAUSE_SECONDS = 1.1  # it allows one request per second
_WIDTH = 960  # one of the sizes Wikimedia keeps ready

_DOWNLOADS_AT_ONCE = 4
_TRIES = 4
_FIRST_WAIT_SECONDS = 2.0
"""Doubled after every try. Wikimedia's search is often busy for some seconds."""
_LONGEST_WAIT_SECONDS = 30.0
_MAX_PAGE_BYTES = 10 * 1024 * 1024
_ENOUGH_WIDTH = 1000
"""Larger copies of a picture take longer to download and are not matched better."""
_MIN_SIDE = 32
"""Pictures smaller than this both ways are icons and tracking dots."""

_ADDRESS = re.compile(r"(?:[\w-]+\.)+[^\W\d_]{2,}(?::\d+)?(?:[/?#]\S*)?")


@dataclass(frozen=True, slots=True)
class WebPicture:
    url: str
    title: str
    page_url: str
    """The page to open to see where the picture came from."""


def web_address(text: str) -> str | None:
    """Return the address in ``text``, or ``None`` if it is words to search for."""
    text = text.strip()
    if re.match(r"https?://\S+$", text, re.IGNORECASE):
        return text
    return f"https://{text}" if _ADDRESS.fullmatch(text) else None


def collect_web_pictures(
    text: str,
    download_dir: Path,
    cancel: threading.Event | None = None,
    limit: int | None = None,
    on_status: StatusCallback | None = None,
) -> CandidateBatch:
    """Download the pictures found for some words, or on the page at an address."""
    text = text.strip()
    if not text:
        raise CandidateSourceError("Enter words to search for, or a website address.")
    cancel = cancel or threading.Event()

    def status(message: str) -> None:
        logger.info(message)
        if on_status is not None:
            on_status(message)

    address = web_address(text)
    if address:
        status(f"Reading {urlsplit(address).hostname}…")
        pictures = _page_pictures(address, cancel)[: limit or MAX_PAGE_PICTURES]
        if not pictures:
            raise CandidateSourceError(
                "No pictures were found on that page. Pages that load their pictures "
                "with scripts or need a login cannot be read."
            )
    else:
        pictures = _search_words(text, limit or DEFAULT_PICTURES, cancel, status)
    return _download(pictures, download_dir, cancel, status)


# --- Requests ----------------------------------------------------------------


def _pause(seconds: float, cancel: threading.Event) -> None:
    if cancel.wait(seconds):
        raise CandidateSourceError("Collection cancelled.")


def _with_retries(action: Callable[[], object], cancel: threading.Event):
    """Run ``action``, waiting and trying again when a server asks to slow down."""
    for attempt in range(1, _TRIES + 1):
        _pause(0, cancel)
        try:
            return action()
        except TooManyRequestsError as exc:
            if attempt == _TRIES or exc.retry_after > _LONGEST_WAIT_SECONDS:
                raise
            _pause(exc.retry_after or _FIRST_WAIT_SECONDS * 2 ** (attempt - 1), cancel)


def _get(
    url: str, cancel: threading.Event, params: dict | None = None
) -> tuple[bytes, requests.Response]:
    """Read one address, without retrying."""
    host = urlsplit(url).hostname
    try:
        with requests.get(
            url,
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=(10, 30),
            stream=True,
        ) as response:
            if response.status_code in (429, 503):
                raise TooManyRequestsError(
                    f"{host} is too busy (HTTP {response.status_code})",
                    retry_after_seconds(response),
                )
            if response.status_code != 200:
                raise CandidateSourceError(
                    f"{host} answered with HTTP {response.status_code}"
                )
            data = bytearray()
            for chunk in response.iter_content(64 * 1024):
                _pause(0, cancel)
                data += chunk
                if len(data) > _MAX_PAGE_BYTES:
                    raise CandidateSourceError(f"The page at {host} is too large.")
            return bytes(data), response
    except (requests.RequestException, UnicodeError) as exc:
        raise CandidateSourceError(
            f"Could not read {host} ({type(exc).__name__})"
        ) from exc


def _get_json(url: str, params: dict, cancel: threading.Event) -> dict:
    host = urlsplit(url).hostname

    def fetch():
        data, response = _get(url, cancel, params)
        try:
            answer = json.loads(data)
        except ValueError as exc:
            raise CandidateSourceError(f"{host} sent an unreadable answer") from exc
        if not isinstance(answer, dict):
            raise CandidateSourceError(f"{host} sent an unexpected answer")
        error = answer.get("error")
        if error:  # Wikimedia reports problems with HTTP 200
            code = error.get("code", "") if isinstance(error, dict) else str(error)
            if "busy" in code or "ratelimited" in code or "maxlag" in code:
                raise TooManyRequestsError(
                    f"{host} is too busy", retry_after_seconds(response)
                )
            raise CandidateSourceError(f"{host} refused the search ({code})")
        return answer

    return _with_retries(fetch, cancel)


# --- Searching by words ------------------------------------------------------


def _search_words(
    words: str, count: int, cancel: threading.Event, status: StatusCallback
) -> list[WebPicture]:
    sources = {
        "Wikipedia": _search_wikipedia,
        "Wikimedia Commons": _search_commons,
        "Openverse": _search_openverse,
    }
    searches = {name: search(words, cancel) for name, search in sources.items()}
    totals = dict.fromkeys(sources, 0)
    chosen: dict[str, WebPicture] = {}
    problems = []
    # Take one from each source in turn. Every source is then represented, and none
    # is asked for more results than are used.
    while searches and len(chosen) < count:
        for name in list(searches):
            if not totals[name]:
                status(f"Searching {name}…")
            try:
                picture = next(searches[name], None)
            except CandidateSourceError as exc:
                _pause(0, cancel)  # stopping is not a problem with the source
                logger.warning("%s: %s", name, exc)
                problems.append(str(exc))
                picture = None
            if picture is None:
                del searches[name]
                continue
            totals[name] += 1
            chosen.setdefault(_picture_key(picture.url), picture)
            if len(chosen) == count:
                break
    for name, total in totals.items():
        logger.info("%s: %d pictures", name, total)
    if not chosen:
        if len(problems) == len(sources):
            raise CandidateSourceError(
                f"The internet search did not work. {'. '.join(problems)}."
            )
        raise CandidateSourceError(f"No pictures were found for {words!r}.")
    return list(chosen.values())


def _picture_key(url: str) -> str:
    """Identify a picture; the three sources often share Wikimedia's files."""
    parts = urlsplit(url)
    if (parts.hostname or "").endswith(".wikimedia.org"):
        pieces = parts.path.split("/")
        # .../thumb/a/a8/Name.jpg/960px-Name.jpg or .../a/a8/Name.jpg
        return unquote(pieces[-2] if "thumb" in pieces else pieces[-1])
    return url


def _wikimedia_pages(
    api: str, params: dict, cancel: threading.Event
) -> Iterator[dict]:
    """Yield search results in order of relevance."""
    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "generator": "search",
        "gsrlimit": _WIKIMEDIA_BATCH,
        **params,
    }
    more: dict = {}
    while True:
        answer = _get_json(api, params | more, cancel)
        pages = answer.get("query", {}).get("pages", [])
        yield from sorted(pages, key=lambda page: page.get("index", 0))
        more = answer.get("continue")
        if not more or not pages:
            return


def _search_wikipedia(words: str, cancel: threading.Event) -> Iterator[WebPicture]:
    """Yield the main picture of each matching article."""
    params = {
        "gsrsearch": words,
        "gsrnamespace": 0,
        "prop": "pageimages|info",
        "inprop": "url",
        "piprop": "thumbnail",
        "pilimit": _WIKIMEDIA_BATCH,
        "pithumbsize": _WIDTH,
        "pilicense": "any",
    }
    for page in _wikimedia_pages(_WIKIPEDIA, params, cancel):
        url = page.get("thumbnail", {}).get("source")
        if url:
            yield WebPicture(url, page["title"], page.get("fullurl", ""))


def _search_commons(words: str, cancel: threading.Event) -> Iterator[WebPicture]:
    params = {
        "gsrsearch": f"{words} filetype:bitmap",
        "gsrnamespace": 6,
        "prop": "imageinfo",
        "iiprop": "url",
        "iiurlwidth": _WIDTH,
    }
    for page in _wikimedia_pages(_COMMONS, params, cancel):
        info = (page.get("imageinfo") or [{}])[0]
        url = info.get("thumburl") or info.get("url")
        if url:
            title = Path(page["title"].removeprefix("File:")).stem
            yield WebPicture(url, title, info.get("descriptionurl", ""))


def _search_openverse(words: str, cancel: threading.Event) -> Iterator[WebPicture]:
    for page in range(1, _OPENVERSE_MAX_PAGES + 1):
        if page > 1:
            _pause(_OPENVERSE_PAUSE_SECONDS, cancel)
        answer = _get_json(
            _OPENVERSE, {"q": words, "page": page, "page_size": _OPENVERSE_BATCH}, cancel
        )
        for item in answer.get("results") or []:
            if item.get("url"):
                yield WebPicture(
                    item["url"],
                    item.get("title") or "untitled",
                    item.get("foreign_landing_url") or "",
                )
        if page >= (answer.get("page_count") or 0):
            return


# --- Reading one page --------------------------------------------------------


def _page_pictures(address: str, cancel: threading.Event) -> list[WebPicture]:
    host = (urlsplit(address).hostname or "").lower()
    if host == "instagram.com" or host.endswith(".instagram.com"):
        raise CandidateSourceError("Instagram pages cannot be read as a website.")
    data, response = _with_retries(lambda: _get(address, cancel), cancel)
    kind = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if kind.startswith("image/"):
        return [WebPicture(response.url, _title_from(response.url), response.url)]
    if kind not in ("text/html", "application/xhtml+xml", ""):
        raise CandidateSourceError(f"That address is not a web page ({kind}).")
    parser = _PictureParser(response.url)
    declared = "charset" in response.headers.get("Content-Type", "").lower()
    encoding = response.encoding if declared else "utf-8"
    try:
        html = data.decode(encoding or "utf-8", errors="replace")
    except LookupError:  # a made-up encoding name
        html = data.decode("utf-8", errors="replace")
    parser.feed(html)
    return [
        WebPicture(url, title or _title_from(url), response.url)
        for url, title in parser.pictures.items()
    ]


def _title_from(url: str) -> str:
    return Path(unquote(urlsplit(url).path)).stem or "picture"


class _PictureParser(HTMLParser):
    """Finds the address of every picture on a page, in order, without repeats."""

    _LAZY = ("data-src", "data-original", "data-lazy-src", "data-lazy")
    """Where pages keep the real address until the picture is scrolled into view."""

    def __init__(self, page_url: str) -> None:
        super().__init__()
        self._base = page_url
        self.pictures: dict[str, str] = {}
        """Address to description."""

    def handle_starttag(self, tag, attrs) -> None:
        values = {name: value or "" for name, value in attrs}
        if tag == "base" and values.get("href"):
            self._base = self._join(values["href"]) or self._base
        elif tag == "img":
            self._add_img(values)
        elif tag == "source" and values.get("type", "image/").startswith("image/"):
            self._add(_best_copy(values.get("srcset") or values.get("data-srcset", "")))
        elif tag == "video":
            self._add(values.get("poster", ""))
        elif tag == "meta":
            name = (values.get("property") or values.get("name", "")).lower()
            if name in ("og:image", "twitter:image"):
                self._add(values.get("content", ""))
        elif tag == "a":
            self._add_link(values.get("href", ""))
        for url in re.findall(r"url\(\s*['\"]?([^'\")]+)", values.get("style", "")):
            self._add(url)

    def _add_img(self, values: dict[str, str]) -> None:
        # One address per picture: a good copy, or the lazily loaded one.
        for text in (
            _best_copy(values.get("srcset") or values.get("data-srcset", "")),
            *(values.get(name, "") for name in self._LAZY),
            values.get("src", ""),
        ):
            if self._add(text, values.get("alt", "").strip()):
                return

    def _add_link(self, href: str) -> None:
        """Add links that open a picture, such as a gallery's full-size copies."""
        path = urlsplit(self._join(href) or "").path
        # A wiki's "File:Name.jpg" is a page about a picture.
        if Path(path).suffix.lower() in IMAGE_SUFFIXES and ":" not in unquote(path):
            self._add(href)

    def _join(self, text: str) -> str | None:
        try:
            url = urldefrag(urljoin(self._base, text.strip())).url
            parts = urlsplit(url)
        except ValueError:
            return None
        return url if parts.scheme in ("http", "https") and parts.hostname else None

    def _add(self, text: str, title: str = "") -> bool:
        url = self._join(text) if text.strip() else None
        if url is None or urlsplit(url).path.lower().endswith(".svg"):
            return False
        self.pictures[url] = self.pictures.get(url) or title
        return True


def _best_copy(srcset: str) -> str:
    """Choose from a ``srcset`` such as "a.jpg 300w, b.jpg 1200w" or "a.jpg 1x".

    Takes the smallest copy that is wide enough, or else the largest one.
    """
    best, best_rank = "", (False, -math.inf)
    for entry in re.split(r",\s+", srcset.strip()):
        pieces = entry.strip(", ").split()
        if not pieces:
            continue
        try:
            size = float(pieces[1][:-1]) if len(pieces) > 1 else 1.0
        except ValueError:
            size = 0.0
        enough = pieces[-1].endswith("w") and size >= _ENOUGH_WIDTH
        rank = (enough, -size if enough else size)
        if rank > best_rank:
            best, best_rank = pieces[0], rank
    return best


# --- Downloading -------------------------------------------------------------


def _download(
    pictures: list[WebPicture],
    folder: Path,
    cancel: threading.Event,
    status: StatusCallback,
) -> CandidateBatch:
    folder.mkdir(parents=True, exist_ok=True)
    batch = CandidateBatch([])
    small = 0

    def fetch(number: int, picture: WebPicture) -> Path | None:
        # The number keeps pictures with the same title apart.
        name = f"{number:04}_{picture.title[:60]}"
        path = _with_retries(
            lambda: download_image(picture.url, folder, name, USER_AGENT), cancel
        )
        return None if _is_icon(path) else path

    pool = ThreadPoolExecutor(_DOWNLOADS_AT_ONCE, thread_name_prefix="download")
    try:
        waiting = deque(
            (picture, pool.submit(fetch, number, picture))
            for number, picture in enumerate(pictures, start=1)
        )
        last_status = 0.0
        while waiting:
            _pause(0, cancel)
            picture, future = waiting.popleft()
            if time.monotonic() - last_status > 0.5:
                last_status = time.monotonic()
                done = len(pictures) - len(waiting)
                status(f"Downloading picture {done} of {len(pictures)}")
            try:
                path = future.result()
            except (CandidateSourceError, OSError) as exc:
                _pause(0, cancel)
                batch.problems.append(f"{picture.title}: download failed ({exc})")
                continue
            if path is None:
                small += 1
                continue
            batch.candidates.append(
                CandidateProfile(path.name, picture.title, path, picture.page_url)
            )
    finally:
        pool.shutdown(cancel_futures=True)
    if small:
        logger.info("Left out %d icons", small)
    if not batch.candidates and not batch.problems:
        raise CandidateSourceError("Only small icons were found on that page.")
    status(f"Downloaded {len(batch.candidates)} of {len(pictures)} pictures")
    return batch


def _is_icon(path: Path) -> bool:
    """Delete and report a picture too small to be worth comparing."""
    try:
        with Image.open(path) as image:
            size = image.size
    except Exception:  # unreadable: the comparison reports it like any other file
        return False
    if max(size) >= _MIN_SIDE:
        return False
    path.unlink()
    return True
