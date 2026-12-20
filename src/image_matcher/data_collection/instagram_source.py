"""Visible-browser collection of follower profile pictures.

The user completes any Instagram sign-in manually. This module does not solve
CAPTCHAs, hide automation, or attempt to defeat access controls. If Instagram
asks for a check, the user answers it; if the list stops loading, collection ends
with what was read.

Instagram's terms forbid automated collection without permission, so using this
can get an account restricted. Its page structure is not a stable API either, so
extraction is defensive and may need maintenance when the site changes.
"""

from __future__ import annotations

import base64
import logging
import re
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from image_matcher.data_collection.image_downloader import (
    PictureServerUnreachableError,
    download_image,
    save_image,
)
from image_matcher.errors import CandidateSourceError
from image_matcher.models import CandidateBatch, CandidateProfile

logger = logging.getLogger(__name__)

_RESERVED = {
    "accounts", "about", "challenge", "developer", "direct", "explore", "legal",
    "p", "reel", "reels", "stories", "web",
}  # fmt: skip

StatusCallback = Callable[[str], None]

BROWSER_PROFILE = Path.home() / ".image_matcher" / "browser"
"""Keeps the Instagram login between runs, apart from the user's own browser.
Anyone who can read this folder could use that login."""


@dataclass(frozen=True, slots=True)
class InstagramCollectionOptions:
    wait_seconds: float = 5.0
    """Pause after each scroll."""
    max_scrolls: int = 1000
    stable_rounds: int = 5
    """Stop after this many scrolls in a row bring nothing new."""
    login_wait_seconds: int = 300
    list_wait_seconds: int = 60


def _profile_username(url: str) -> str:
    parsed = urlsplit(url if "://" in url else f"https://{url}")
    host = (parsed.hostname or "").lower().removeprefix("www.")
    parts = [p for p in parsed.path.split("/") if p]
    if parsed.scheme not in {"http", "https"} or host != "instagram.com" or not parts:
        raise CandidateSourceError("Enter a valid Instagram profile URL.")
    username = parts[0].lstrip("@").strip()
    if not re.fullmatch(r"[A-Za-z0-9._]{1,30}", username) or username.lower() in _RESERVED:
        raise CandidateSourceError("The URL does not look like an Instagram profile URL.")
    return username


def collect_instagram_followers(
    profile_url: str,
    download_dir: Path,
    options: InstagramCollectionOptions = InstagramCollectionOptions(),
    cancel: threading.Event | None = None,
    limit: int | None = None,
    on_status: StatusCallback | None = None,
    make_driver: Callable[[], object] | None = None,
    browser_profile: Path | None = None,
) -> CandidateBatch:
    """Open Chrome, wait for the user to sign in, and collect follower pictures.

    With ``browser_profile`` the login is kept in that folder for the next run.
    Stops reading the list once ``limit`` followers are found. ``make_driver``
    replaces the browser in tests.
    """
    username = _profile_username(profile_url)
    cancel = cancel or threading.Event()
    try:
        from selenium.common.exceptions import (
            InvalidSessionIdException,
            NoSuchWindowException,
            SessionNotCreatedException,
        )
    except ImportError as exc:
        raise CandidateSourceError(
            "Instagram collection needs Selenium: pip install -r requirements.txt"
        ) from exc

    def status(message: str) -> None:
        logger.info(message)
        if on_status is not None:
            on_status(message)

    status("Opening Chrome…")
    driver = None
    try:
        # Visible browser: no stealth options or automated login.
        driver = make_driver() if make_driver else _open_chrome(browser_profile)
        profile_page = f"https://www.instagram.com/{username}/"
        driver.get(profile_page)
        _wait_for_sign_in(driver, options, cancel, status)
        # Signing in ends on another page, so go back to the profile.
        driver.get(profile_page)
        dialog, shown = _open_follower_list(driver, username, options, cancel, status)
        records = _read_follower_list(driver, dialog, options, cancel, limit, status)
        if limit is None or len(records) < limit:
            logger.info(
                "The list stopped giving new people at %d; the profile page shows: %s",
                len(records),
                shown or "unknown",
            )
        return _download_pictures(driver, records, download_dir, cancel, status)
    except CandidateSourceError:
        raise
    except SessionNotCreatedException as exc:
        raise CandidateSourceError(
            "Chrome could not start. If a Chrome window from an earlier search is still "
            f"open, close it and try again. ({exc.msg})"
        ) from exc
    except (InvalidSessionIdException, NoSuchWindowException) as exc:
        raise CandidateSourceError("The Chrome window was closed.") from exc
    except Exception as exc:
        raise CandidateSourceError(
            f"Instagram collection failed: {type(exc).__name__}: {exc}"
        ) from exc
    finally:
        if driver is not None:
            driver.quit()


def _open_chrome(profile: Path | None):
    from selenium import webdriver

    options = webdriver.ChromeOptions()
    if profile is not None:
        profile.mkdir(parents=True, exist_ok=True)
        options.add_argument(f"--user-data-dir={profile.resolve()}")
    return webdriver.Chrome(options=options)


def forget_login(profile: Path = BROWSER_PROFILE) -> bool:
    """Delete the saved login. Returns whether there was one."""
    if not profile.exists():
        return False
    shutil.rmtree(profile)
    return True


def _pause(seconds: float, cancel: threading.Event) -> None:
    if cancel.wait(seconds):
        raise CandidateSourceError("Collection cancelled.")


def _wait_for_sign_in(driver, options, cancel, status) -> None:
    """Wait until Instagram has set its session cookie and shows no sign-in page."""
    deadline = time.monotonic() + options.login_wait_seconds
    announced = False
    while not _is_signed_in(driver):
        if not announced:
            status("Please log in to Instagram in the Chrome window. Waiting for you…")
            announced = True
        if time.monotonic() > deadline:
            raise CandidateSourceError(
                f"No login within {options.login_wait_seconds} seconds. "
                "Press Start to try again."
            )
        _pause(1, cancel)
    status("Logged in.")


def _is_signed_in(driver) -> bool:
    # Only the cookie's presence matters; its value is never read or logged.
    if driver.get_cookie("sessionid") is None:
        return False
    # Two-factor and security checks must be finished by the user first.
    path = urlsplit(driver.current_url).path
    waiting_pages = ("/accounts/login", "/accounts/suspended", "/challenge", "/auth_platform")
    return not path.startswith(waiting_pages)


def _open_follower_list(driver, username, options, cancel, status):
    """Click the Followers link and wait for the popup that really lists people.

    Returns the popup and the text of the link, such as "48 followers".
    """
    from selenium.common.exceptions import WebDriverException
    from selenium.webdriver.common.by import By

    status(f"Opening the followers of {username}…")
    deadline = time.monotonic() + options.list_wait_seconds
    next_click = 0.0
    shown = ""
    while time.monotonic() < deadline:
        dialog = driver.execute_script(_FIND_FOLLOWER_DIALOG)
        if dialog is not None:
            return dialog, shown
        if time.monotonic() >= next_click:
            # The address works in every language, unlike the word "followers". It must
            # match exactly: "Followed by ..." leads to /followers/mutualOnly.
            links = driver.find_elements(
                By.CSS_SELECTOR,
                f'a[href="/{username}/followers/" i], a[href="/{username}/followers" i]',
            ) or driver.find_elements(By.XPATH, _FOLLOWERS_BY_TEXT)
            if links:
                try:
                    # Lets the user compare the total with what was collected.
                    shown = " ".join(links[0].text.split())
                    links[0].click()
                    logger.info("The profile page shows: %s", shown)
                    next_click = time.monotonic() + 10  # give the list time to load
                except WebDriverException:
                    # Usually covered by a popup; the user can close it.
                    logger.debug("Followers link is not clickable yet", exc_info=True)
        _pause(1, cancel)
    logger.warning(
        "Page when giving up: %s, popups: %d, followers link clicked: %s",
        urlsplit(driver.current_url).path,
        len(driver.find_elements(By.CSS_SELECTOR, 'div[role="dialog"]')),
        next_click > 0,
    )
    raise CandidateSourceError(
        f"The follower list of {username} did not open. Check that the profile exists, "
        "that your account can see its followers, and close any popup covering the page."
    )


def _read_follower_list(
    driver, dialog, options, cancel, limit, status
) -> dict[str, str]:
    """Scroll through the list and return username -> picture URL."""
    records: dict[str, str] = {}
    unchanged = 0
    for _ in range(options.max_scrolls):
        before = len(records)
        for follower, image_url in driver.execute_script(_READ_ROWS, dialog):
            records.setdefault(follower, image_url)
        if limit is not None and len(records) >= limit:
            return dict(list(records.items())[:limit])
        unchanged = unchanged + 1 if len(records) == before else 0
        if unchanged >= options.stable_rounds:
            break
        status(f"Reading the follower list: {len(records)} found so far")
        driver.execute_script(_SCROLL, dialog)
        _pause(max(1.0, options.wait_seconds), cancel)
    if not records:
        raise CandidateSourceError(
            "The follower list opened but no one could be read. "
            "Instagram may have changed its page structure."
        )
    return records


def _download_pictures(
    driver, records, download_dir, cancel, status
) -> CandidateBatch:
    download_dir.mkdir(parents=True, exist_ok=True)
    batch = CandidateBatch([])
    use_browser = False
    for number, (follower, image_url) in enumerate(records.items(), start=1):
        _pause(0, cancel)
        if number % 10 == 1:
            status(f"Downloading picture {number} of {len(records)}")
        try:
            path = None
            if not use_browser:
                try:
                    path = download_image(image_url, download_dir, follower)
                except PictureServerUnreachableError as exc:
                    # Chrome has just shown these pictures, so it can reach them.
                    logger.warning("%s; using Chrome for the pictures instead", exc)
                    use_browser = True
            if path is None:
                path = _download_in_browser(driver, image_url, download_dir, follower)
        except (CandidateSourceError, OSError) as exc:
            batch.problems.append(f"{follower}: picture download failed ({exc})")
            continue
        batch.candidates.append(
            CandidateProfile(
                follower, follower, path, f"https://www.instagram.com/{follower}/"
            )
        )
    status(f"Downloaded {len(batch.candidates)} of {len(records)} pictures")
    return batch


def _download_in_browser(driver, url: str, folder: Path, username: str) -> Path:
    from selenium.common.exceptions import TimeoutException

    driver.set_script_timeout(30)
    try:
        reply = driver.execute_async_script(_FETCH_PICTURE, url)
    except TimeoutException as exc:
        raise CandidateSourceError("Chrome took too long to load the picture") from exc
    if "error" in reply:
        raise CandidateSourceError(f"Chrome could not load the picture: {reply['error']}")
    return save_image(base64.b64decode(reply["data"]), reply["type"], folder, username)


_FOLLOWERS_BY_TEXT = (
    "//*[self::a or self::button][contains(translate(normalize-space(.), "
    "'FOLLOWERS', 'followers'), 'followers')]"
)

# Returns [username, picture URL] pairs found inside ``root``.
_ROWS_FUNCTION = r"""
const reserved = new Set(%s);
const userOf = a => {
  const m = (a.getAttribute('href') || '').match(/^\/([A-Za-z0-9._]{1,30})\/?(?:\?.*)?$/);
  return m && !reserved.has(m[1].toLowerCase()) ? m[1] : null;
};
const readRows = root => {
  const found = new Map();
  for (const link of root.querySelectorAll('a[href]')) {
    const user = userOf(link);
    if (!user || found.has(user)) continue;
    // Climb to the row's picture, but never into a part that also holds another
    // person, or their picture would be saved under this name.
    for (let node = link; node && node !== root; node = node.parentElement) {
      const others = [...node.querySelectorAll('a[href]')].map(userOf);
      if (others.some(other => other && other !== user)) break;
      const img = node.querySelector('img');
      const src = img && (img.currentSrc || img.src);
      if (src && /^https?:/.test(src)) { found.set(user, src); break; }
    }
  }
  return [...found];
};
""" % sorted(_RESERVED)

# Cookie, login and notification popups are dialogs too, but list no people.
_FIND_FOLLOWER_DIALOG = (
    _ROWS_FUNCTION
    + r"""
for (const dialog of document.querySelectorAll('div[role="dialog"]')) {
  if (!dialog.querySelector('input[type="password"]') && readRows(dialog).length)
    return dialog;
}
return null;
"""
)

_READ_ROWS = _ROWS_FUNCTION + "return readRows(arguments[0]);"

_SCROLL = r"""
const dialog = arguments[0];
let target = dialog, best = 0;
for (const el of [dialog, ...dialog.querySelectorAll('*')]) {
  const overflow = getComputedStyle(el).overflowY;
  const room = el.scrollHeight - el.clientHeight;
  if ((overflow === 'auto' || overflow === 'scroll') && room > best) {
    best = room; target = el;
  }
}
target.scrollTop = target.scrollHeight;
"""

_FETCH_PICTURE = r"""
const [url, done] = arguments;
fetch(url, {credentials: 'omit'}).then(async response => {
  if (!response.ok) return done({error: 'HTTP ' + response.status});
  const blob = await response.blob();
  const reader = new FileReader();
  reader.onload = () => done({type: blob.type, data: reader.result.split(',')[1] || ''});
  reader.onerror = () => done({error: 'unreadable data'});
  reader.readAsDataURL(blob);
}).catch(error => done({error: error.message}));
"""
