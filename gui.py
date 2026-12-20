"""Open the image matcher window:  python gui.py"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from image_matcher.gui.app import main

if __name__ == "__main__":
    sys.exit(main(ROOT / "results"))
