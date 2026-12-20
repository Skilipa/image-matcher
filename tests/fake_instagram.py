"""A tiny local site that behaves like the parts of Instagram the collector uses.

It shows the popups that get in the way (cookies, login, notifications), logs the
visitor in after a delay as if a person had typed their password, and loads the
follower list in batches while it is scrolled. Tests never contact Instagram.
"""

from __future__ import annotations

import io
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from synthetic import make_scene

FOLLOWER_COUNT = 30
NO_PICTURE = 5
"""This follower's picture never loads."""

_LOGGED_OUT = """
<a href="/owner/followers/">30 followers</a>
<div role="dialog">Allow cookies? <a href="/legal/cookies/">Policy</a></div>
<div role="dialog">Log in to continue <input type="password"></div>
<script>setTimeout(() => location = '/fake-login-completed', LOGIN_DELAY)</script>
"""

_PROFILE = """
<a href="/owner/followers/mutualOnly" id="mutual">Followed by stranger_1 and stranger_2</a>
<a href="/owner/followers/" id="open">30 followers</a>
<div role="dialog">Turn on notifications? <button>Not now</button></div>
<script>
const row = i => `<div class="row" style="height:60px"><div><a href="/user_${i}/">` +
  (i === NO_PICTURE ? '<img>' : `<img src="/picture/${i}.png" width="44">`) +
  `</a></div><div><a href="/user_${i}/">user_${i}</a></div><button>Follow</button></div>`;
document.getElementById('mutual').onclick = event => {
  event.preventDefault();
  document.body.insertAdjacentHTML('beforeend', '<div role="dialog">' + [1, 2].map(i =>
    `<div><a href="/stranger_${i}/"><img src="/picture/${i}.png" width="44"></a></div>`
  ).join('') + '</div>');
};
document.getElementById('open').onclick = event => {
  event.preventDefault();
  const dialog = document.createElement('div');
  dialog.setAttribute('role', 'dialog');
  dialog.innerHTML = '<h1>Followers</h1><div id="list" style="height:300px;overflow-y:auto"></div>';
  document.body.appendChild(dialog);
  const list = dialog.querySelector('#list');
  let shown = 0;
  const more = () => {
    for (let n = 0; n < 12 && shown < FOLLOWER_COUNT; n++)
      list.insertAdjacentHTML('beforeend', row(shown++));
  };
  setTimeout(more, 700);
  list.onscroll = () => {
    if (list.scrollTop + list.clientHeight >= list.scrollHeight - 5) setTimeout(more, 200);
  };
};
</script>
"""


class FakeInstagram:
    """Use as a context manager; ``url`` is the address of the running site."""

    def __init__(self, login_delay_ms: int = 4000) -> None:
        site = self
        self.logged_in_at_profile = 0
        """How often the profile was opened after signing in."""

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                path = urlsplit(self.path).path
                signed_in = "sessionid=" in (self.headers.get("Cookie") or "")
                if path == "/fake-login-completed":
                    self.send_response(302)
                    self.send_header("Set-Cookie", "sessionid=fake; Path=/; HttpOnly; Max-Age=86400")
                    self.send_header("Location", "/accounts/onetap/")
                    self.end_headers()
                elif path.startswith("/picture/"):
                    number = int(path.removeprefix("/picture/").removesuffix(".png"))
                    buffer = io.BytesIO()
                    make_scene(number, (150, 150)).save(buffer, "PNG")
                    self._reply(buffer.getvalue(), "image/png")
                elif path == "/owner/" and signed_in:
                    site.logged_in_at_profile += 1
                    self._page(_PROFILE)
                elif path == "/owner/":
                    self._page(_LOGGED_OUT)
                else:
                    self._page("<p>Save your login info?</p>")

            def _page(self, body: str) -> None:
                for name, value in {
                    "LOGIN_DELAY": login_delay_ms,
                    "FOLLOWER_COUNT": FOLLOWER_COUNT,
                    "NO_PICTURE": NO_PICTURE,
                }.items():
                    body = body.replace(name, str(value))
                self._reply(f"<!doctype html>{body}".encode(), "text/html")

            def _reply(self, data: bytes, content_type: str) -> None:
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"

    def __enter__(self) -> FakeInstagram:
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc_info) -> None:
        self._server.shutdown()
        self._server.server_close()


def make_fake_driver(site: FakeInstagram, options=None):
    """Return an invisible Chrome that opens ``site`` in place of Instagram."""
    from selenium import webdriver

    class RedirectedChrome(webdriver.Chrome):
        def get(self, url: str) -> None:
            super().get(url.replace("https://www.instagram.com", site.url))

    options = options or webdriver.ChromeOptions()
    options.add_argument("--headless=new")
    return RedirectedChrome(options=options)
