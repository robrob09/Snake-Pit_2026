from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent
SOURCE_DIR = ROOT_DIR / "source"

if str(SOURCE_DIR) not in sys.path:
    sys.path.insert(0, str(SOURCE_DIR))

from app import main

if __name__ == "__main__":
    raise SystemExit(main())
