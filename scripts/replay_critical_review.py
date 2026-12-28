"""Replay labelled review examples through the current detector.

Labels are copied unchanged; replaying development examples is not an
independent evaluation of the new detector.
"""

import argparse
from collections import defaultdict
from contextlib import closing
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import CriticalInfoDetector
from core.log_parser import LogPageParser

CORPUS = ROOT / "AppData/parser-corpus"
DATABASE = ROOT / "AppData/critical-info/signals.sqlite3"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError(f"Review replay already exists: {args.out}")
    review = json.loads(args.review.read_text(encoding="utf-8"))
    wanted = defaultdict(list)
    for group, stratum in review["strata"].items():
        for number, row in enumerate(stratum["sample"]):
            if row.get("annotation", {}).get("importance"):
                wanted[row["game_id"]].append((group, number, row))
    detector_path = ROOT / "source/core/critical_info.py"
    detector_hash = sha256(detector_path.read_bytes()).hexdigest()
    groups = defaultdict(list)
    with closing(sqlite3.connect(DATABASE.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for gid, rows in wanted.items():
            item = db.execute("SELECT sha256 FROM games WHERE id=?", (gid,)).fetchone()
            if not item:
                raise ValueError(f"Game {gid} is absent from the saved index")
            html = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
            if sha256(html).hexdigest() != item[0]:
                raise ValueError(f"Game {gid} no longer matches the saved index")
            log = LogPageParser.parse(html)
            detector = CriticalInfoDetector(log.players)
            signals = defaultdict(list)
            for event in log.events:
                for signal in detector.feed(event):
                    signals[signal.event_index].append({"kind": signal.kind, "role": signal.role, "targets": signal.targets,
                        "level": signal.level, "reason": signal.reason, "detected_index": signal.detected_index})
            for group, number, row in rows:
                index = row["source_index"]
                event = log.events[index]
                if event.text != row["text"] or event.actor != row["actor"]:
                    raise ValueError(f"Review source does not match game {gid}, event {index}")
                groups[group].append({"sample_index": number, "game_id": gid, "source_index": index,
                                      "text": row["text"], "annotation": row["annotation"],
                                      "previous_kind": row["kind"], "previous_targets": row.get("targets", []),
                                      "current_signals": signals.get(index, [])})
    if sha256(detector_path.read_bytes()).hexdigest() != detector_hash:
        raise RuntimeError("Detector changed during review replay")
    output = {"source_review": str(args.review), "source_detector_sha256": review["metadata"].get("detector_sha256"),
              "current_detector_sha256": detector_hash, "games": len(wanted), "groups": groups,
              "note": "Labels and development examples are unchanged; this is not an independent accuracy estimate."}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(output, file, ensure_ascii=False, indent=2)
    print(f"Replayed {sum(map(len, groups.values()))} labelled examples from {len(wanted)} games")


if __name__ == "__main__":
    main()
