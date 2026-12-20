"""Creating output folders and safe file names."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path


def create_run_directory(output_dir: Path) -> Path:
    """Create a new folder for one run, never reusing an existing one."""
    output_dir.mkdir(parents=True, exist_ok=True)
    name = datetime.now().strftime("run_%Y%m%d_%H%M%S")
    attempt = 1
    while True:
        path = output_dir / (name if attempt == 1 else f"{name}_{attempt}")
        try:
            path.mkdir()
            return path
        except FileExistsError:
            attempt += 1


def safe_file_name(text: str) -> str:
    """Reduce any text to characters that are safe in a file name."""
    return re.sub(r"[^\w.-]+", "_", text).strip("._")[:80] or "unnamed"
