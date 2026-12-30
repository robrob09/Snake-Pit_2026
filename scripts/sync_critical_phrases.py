"""Vendor the pure Python detector in an independently deployable backend."""

from argparse import ArgumentParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODULES = ("critical_info", "critical_decisions", "critical_monitor", "critical_phrases")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--backend", type=Path, default=ROOT.parent / "SnakePitBackend")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    target = args.backend / "snakepit_backend/game"
    if not (target / "log_parser.py").is_file():
        parser.error(f"Missing backend game parser in {target}")
    for module in MODULES:
        source = ROOT / f"source/core/{module}.py"
        copy = target / source.name
        body = source.read_text(encoding="utf-8")
        if args.check:
            if not copy.exists() or copy.read_text(encoding="utf-8") != body:
                raise SystemExit(f"Detector out of sync: {copy}")
        else:
            copy.write_text(body, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
