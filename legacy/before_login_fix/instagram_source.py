"""Visible-browser collection of follower profile pictures.

The user completes any Instagram sign-in manually. This module does not solve
CAPTCHAs, hide automation, or attempt to defeat access controls. Instagram's
DOM is not a stable API, so extraction is deliberately defensive and may need
maintenance when the site changes.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from image_matcher.data_collection.image_downloader import download_image
from image_matcher.errors import CandidateSourceError
from image_matcher.models import CandidateBatch, CandidateProfile

logger = logging.getLogger(__name__)
_RESERVED = {"accounts", "about", "developer", "direct", "explore", "legal", "p", "reel", "reels", "stories", "web"}


@dataclass(frozen=True, slots=True)
class InstagramCollectionOptions:
    wait_seconds: float = 5.0
    max_scrolls: int = 1000
    stable_rounds: int = 3
    login_wait_seconds: int = 180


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
    cancel=None,
) -> CandidateBatch:
    """Open a visible Chrome window, collect currently visible follower rows,
    scroll and wait for more rows, then download each distinct profile image.

    Selenium must already be installed in the user's environment. Chrome must
    be installed. The user may sign in manually in the opened browser.
    """
    username = _profile_username(profile_url)
    try:
        from selenium import webdriver
        from selenium.common.exceptions import WebDriverException
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
    except ImportError as exc:
        raise CandidateSourceError(
            "Instagram collection needs Selenium in your existing Python environment."
        ) from exc

    download_dir.mkdir(parents=True, exist_ok=True)
    driver = None
    records: dict[str, str] = {}
    try:
        # Visible browser: no stealth options or automated login.
        driver = webdriver.Chrome()
        driver.get(f"https://www.instagram.com/{username}/")
        logger.info("Instagram opened in Chrome. Sign in manually if Instagram asks.")
        deadline = time.monotonic() + options.login_wait_seconds
        dialog = None
        while time.monotonic() < deadline:
            if cancel is not None and cancel.is_set():
                raise CandidateSourceError("Collection cancelled.")
            dialogs = driver.find_elements(By.CSS_SELECTOR, 'div[role="dialog"]')
            if dialogs:
                dialog = dialogs[-1]
                break
            # Try the visible Followers control after the profile is ready.
            try:
                controls = driver.find_elements(By.XPATH, "//*[self::a or self::button][contains(translate(normalize-space(.), 'FOLLOWERS', 'followers'), 'followers')]")
                if controls:
                    controls[0].click()
            except WebDriverException:
                pass
            time.sleep(1)
        if dialog is None:
            raise CandidateSourceError(
                "Followers dialog was not detected. Open the profile, complete any manual sign-in, "
                "and make sure its Followers list is available."
            )

        unchanged = 0
        for scroll_number in range(options.max_scrolls):
            if cancel is not None and cancel.is_set():
                logger.warning("Follower collection cancelled by user.")
                break
            found = _extract_visible_records(driver, By)
            before = len(records)
            records.update(found)
            added = len(records) - before
            logger.info("Follower scan %d: %d new, %d total usernames", scroll_number + 1, added, len(records))
            unchanged = unchanged + 1 if added == 0 else 0
            if unchanged >= options.stable_rounds:
                logger.info("No new follower rows appeared after %d scrolls; stopping.", unchanged)
                break
            _scroll_dialog(driver, By)
            time.sleep(max(1.0, options.wait_seconds))

        if not records:
            raise CandidateSourceError(
                "No follower rows could be read. Instagram may have changed its page structure "
                "or the followers list may not be accessible."
            )

        candidates: list[CandidateProfile] = []
        problems: list[str] = []
        for number, (follower, image_url) in enumerate(records.items(), 1):
            if cancel is not None and cancel.is_set():
                break
            try:
                path = download_image(image_url, download_dir, follower)
                candidates.append(CandidateProfile(follower, follower, path))
            except Exception as exc:
                problems.append(f"{follower}: picture download failed ({exc})")
            if number % 25 == 0:
                logger.info("Downloaded %d of %d follower pictures", number, len(records))
        logger.info("Follower collection finished: %d pictures downloaded, %d skipped", len(candidates), len(problems))
        return CandidateBatch(candidates, problems)
    except CandidateSourceError:
        raise
    except Exception as exc:
        raise CandidateSourceError(f"Instagram collection failed: {type(exc).__name__}: {exc}") from exc
    finally:
        if driver is not None:
            driver.quit()


def _extract_visible_records(driver, By) -> dict[str, str]:
    """Extract username links and an image URL from each nearby DOM row."""
    script = r"""
    const dialog = document.querySelector('div[role="dialog"]');
    if (!dialog) return [];
    const out = [];
    const seen = new Set();
    for (const a of dialog.querySelectorAll('a[href]')) {
      const href = a.getAttribute('href') || '';
      const m = href.match(/^\/([A-Za-z0-9._]{1,30})\/?(?:\?.*)?$/);
      if (!m) continue;
      const user = m[1];
      if (seen.has(user.toLowerCase())) continue;
      let node = a;
      let img = null;
      for (let i = 0; i < 6 && node && node !== dialog; i++, node = node.parentElement) {
        img = node.querySelector('img[src], img[srcset]');
        if (img) break;
      }
      if (!img) continue;
      const src = img.currentSrc || img.src || img.getAttribute('src') || '';
      if (!src || src.startsWith('data:')) continue;
      seen.add(user.toLowerCase());
      out.push([user, src]);
    }
    return out;
    """
    result = {}
    for username, image_url in driver.execute_script(script):
        result.setdefault(username, image_url)
    return result


def _scroll_dialog(driver, By) -> None:
    driver.execute_script(r"""
    const dialog = document.querySelector('div[role="dialog"]');
    if (!dialog) return;
    const nodes = [dialog, ...dialog.querySelectorAll('*')];
    let target = dialog;
    let best = 0;
    for (const el of nodes) {
      const style = getComputedStyle(el);
      const overflow = style.overflowY;
      const room = el.scrollHeight - el.clientHeight;
      if ((overflow === 'auto' || overflow === 'scroll') && room > best) {
        best = room; target = el;
      }
    }
    target.scrollTop = target.scrollHeight;
    """)
