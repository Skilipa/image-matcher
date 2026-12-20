"""Runs the collector in real Chrome against a local imitation of Instagram."""

import csv
import logging
import threading

import pytest
import requests

pytest.importorskip("selenium")

from selenium import webdriver
from selenium.common.exceptions import WebDriverException

from fake_instagram import FOLLOWER_COUNT, NO_PICTURE, FakeInstagram, make_fake_driver
from image_matcher import engine
from image_matcher.data_collection import instagram_source
from image_matcher.data_collection.image_downloader import download_image
from image_matcher.data_collection.instagram_source import (
    InstagramCollectionOptions,
    collect_instagram_followers,
    forget_login,
)
from image_matcher.errors import CandidateSourceError, ImageMatcherError
from synthetic import make_avatar, make_scene

FAST = InstagramCollectionOptions(wait_seconds=1)
LINK = "https://www.instagram.com/owner/"


@pytest.fixture
def driver_for():
    def make(site):
        try:
            return make_fake_driver(site)
        except WebDriverException as exc:
            pytest.skip(f"Chrome is not available: {exc.msg}")

    return make


def test_waits_for_login_then_reads_every_follower(tmp_path, driver_for, caplog):
    caplog.set_level(logging.INFO)
    messages = []
    with FakeInstagram(login_delay_ms=4000) as site:
        batch = collect_instagram_followers(
            LINK,
            tmp_path,
            FAST,
            on_status=messages.append,
            make_driver=lambda: driver_for(site),
        )
    waiting = next(i for i, m in enumerate(messages) if "Please log in" in m)
    assert waiting < messages.index("Logged in.")
    assert site.logged_in_at_profile == 1

    assert "stopped giving new people at 29; the profile page shows: 30 followers" in (
        caplog.text
    )
    names = {c.label for c in batch.candidates}
    assert names == {f"user_{i}" for i in range(FOLLOWER_COUNT) if i != NO_PICTURE}
    # Each picture must belong to the person it is saved under.
    for number in (0, NO_PICTURE + 1, FOLLOWER_COUNT - 1):
        (candidate,) = (c for c in batch.candidates if c.label == f"user_{number}")
        expected = tmp_path / "expected.png"
        make_scene(number, (150, 150)).save(expected)
        assert candidate.image_path.read_bytes() == expected.read_bytes()


def test_gives_up_with_a_clear_message_without_login(tmp_path, driver_for):
    options = InstagramCollectionOptions(login_wait_seconds=2)
    with FakeInstagram(login_delay_ms=600_000) as site:
        with pytest.raises(CandidateSourceError, match="No login within 2 seconds"):
            collect_instagram_followers(
                LINK, tmp_path, options, make_driver=lambda: driver_for(site)
            )


def test_can_be_cancelled_while_waiting_for_login(tmp_path, driver_for):
    cancel = threading.Event()
    with FakeInstagram(login_delay_ms=600_000) as site:
        with pytest.raises(CandidateSourceError, match="cancelled"):
            collect_instagram_followers(
                LINK,
                tmp_path,
                cancel=cancel,
                on_status=lambda m: cancel.set() if "log in" in m else None,
                make_driver=lambda: driver_for(site),
            )


def test_whole_search_from_link_to_ranking(tmp_path, driver_for, monkeypatch):
    avatar = tmp_path / "avatar.png"
    make_avatar(make_scene(3, (150, 150))).save(avatar)
    request = engine.SearchRequest(
        avatar, None, tmp_path / "out", limit=8, profile_link=LINK
    )
    with FakeInstagram(login_delay_ms=500) as site:
        driver = driver_for(site)
        monkeypatch.setattr("selenium.webdriver.Chrome", lambda options: driver)
        summary = engine.search(request, logging.NullHandler())
    assert summary.processed == 8  # the limit also stops the collecting
    assert summary.shortlisted[0].candidate.label == "user_3"
    with (summary.run_dir / "ranked.csv").open(encoding="utf-8-sig", newline="") as file:
        first = next(csv.DictReader(file))
    assert first["profile_url"] == "https://www.instagram.com/user_3/"


def test_chrome_fetches_pictures_when_the_server_is_unreachable(
    tmp_path, driver_for, monkeypatch, caplog
):
    attempts = []

    def lookup_fails(url, **kwargs):
        attempts.append(url)
        raise requests.ConnectionError("NameResolutionError: /pic.jpg?token=secret")

    monkeypatch.setattr(requests, "get", lookup_fails)
    with FakeInstagram(login_delay_ms=500) as site:
        batch = collect_instagram_followers(
            LINK, tmp_path, FAST, limit=10, make_driver=lambda: driver_for(site)
        )
    assert len(batch.candidates) == 10
    assert batch.problems == []
    assert len(attempts) == 1  # no point in trying an unreachable server 10 times
    expected = tmp_path / "expected.png"
    make_scene(0, (150, 150)).save(expected)
    assert batch.candidates[0].image_path.read_bytes() == expected.read_bytes()
    assert "address lookup failed" in caplog.text
    assert "secret" not in caplog.text


def test_reasons_are_logged_when_every_download_fails(
    tmp_path, driver_for, monkeypatch
):
    avatar = tmp_path / "avatar.png"
    make_avatar(make_scene(3, (150, 150))).save(avatar)
    request = engine.SearchRequest(
        avatar, None, tmp_path / "out", limit=3, profile_link=LINK
    )

    def refuse(*args):
        raise CandidateSourceError("pictures.test answered with HTTP 403")

    monkeypatch.setattr(instagram_source, "download_image", refuse)
    with FakeInstagram(login_delay_ms=500) as site:
        driver = driver_for(site)
        monkeypatch.setattr("selenium.webdriver.Chrome", lambda options: driver)
        with pytest.raises(ImageMatcherError, match="first problem was.*HTTP 403"):
            engine.search(request, logging.NullHandler())
    (log,) = (tmp_path / "out").glob("run_*/run.log")
    assert log.read_text(encoding="utf-8").count("HTTP 403") == 3


def test_login_is_remembered_until_forgotten(tmp_path, driver_for, monkeypatch):
    profile = tmp_path / "browser"

    def run(name):
        messages = []
        batch = collect_instagram_followers(
            LINK,
            tmp_path / name,
            FAST,
            limit=5,
            on_status=messages.append,
            browser_profile=profile,
        )
        assert len(batch.candidates) == 5
        return any("Please log in" in message for message in messages)

    with FakeInstagram(login_delay_ms=1500) as site:
        driver_for(site).quit()  # skips the test if Chrome is missing
        real_chrome = webdriver.Chrome

        def open_fake(options):
            with monkeypatch.context() as patch:
                patch.setattr(webdriver, "Chrome", real_chrome)
                return make_fake_driver(site, options)

        monkeypatch.setattr(webdriver, "Chrome", open_fake)
        assert run("first") is True
        assert run("second") is False
        assert forget_login(profile) is True
        assert not profile.exists()
        assert run("third") is True
    assert forget_login(tmp_path / "never_used") is False


def test_failure_reason_is_written_to_the_log(tmp_path, driver_for, monkeypatch):
    avatar = tmp_path / "avatar.png"
    make_avatar(make_scene(3, (150, 150))).save(avatar)
    request = engine.SearchRequest(
        avatar, None, tmp_path / "out", profile_link="instagram.com/nobody_here"
    )
    monkeypatch.setattr(
        InstagramCollectionOptions.__init__,
        "__defaults__",
        (1.0, 1000, 5, 10, 3),
    )
    monkeypatch.setattr(
        collect_instagram_followers, "__defaults__",
        (InstagramCollectionOptions(), None, None, None, None, None),
    )
    with FakeInstagram(login_delay_ms=500) as site:
        driver = driver_for(site)
        driver.get("https://www.instagram.com/fake-login-completed")
        monkeypatch.setattr("selenium.webdriver.Chrome", lambda options: driver)
        with pytest.raises(CandidateSourceError, match="did not open"):
            engine.search(request, logging.NullHandler())
    (log,) = (tmp_path / "out").glob("run_*/run.log")
    text = log.read_text(encoding="utf-8")
    assert "ERROR | Collection stopped: The follower list of nobody_here" in text
    assert "Page when giving up: /nobody_here/, popups: 0" in text


@pytest.mark.parametrize(
    "link", ["https://example.com/a", "instagram.com", "instagram.com/explore/", "x y"]
)
def test_bad_links_never_open_a_browser(tmp_path, link):
    with pytest.raises(CandidateSourceError):
        collect_instagram_followers(link, tmp_path, make_driver=pytest.fail)


def test_only_web_addresses_are_downloaded(tmp_path):
    with pytest.raises(CandidateSourceError):
        download_image((tmp_path / "secret.txt").as_uri(), tmp_path, "someone")
