"""Download placeholder portraits from randomuser.me for local accuracy tests.

The site presents these as photos cleared for placeholder use but names no
explicit licence, so keep them local and do not redistribute them.

Run from the project root:  python tools/download_sample_faces.py
"""

from __future__ import annotations

import io
import time
from pathlib import Path

import requests
from PIL import Image

OUTPUT = Path("sample_data/private/faces_raw")
MAX_BYTES = 1_000_000


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    saved = failed = 0
    with requests.Session() as session:
        for group in ("men", "women"):
            for number in range(100):
                path = OUTPUT / f"{group}_{number:02}.jpg"
                if path.exists():
                    continue
                url = f"https://randomuser.me/api/portraits/{group}/{number}.jpg"
                try:
                    response = session.get(url, timeout=(5, 15))
                    response.raise_for_status()
                    if len(response.content) > MAX_BYTES:
                        raise ValueError("file is unexpectedly large")
                    with Image.open(io.BytesIO(response.content), formats=["JPEG"]) as im:
                        im.verify()
                except Exception as exc:
                    print(f"{path.name}: {exc}")
                    failed += 1
                    continue
                path.write_bytes(response.content)
                saved += 1
                time.sleep(0.1)  # be gentle with a free service
    print(f"Saved {saved}, failed {failed}")


if __name__ == "__main__":
    main()
