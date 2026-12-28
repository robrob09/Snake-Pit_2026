"""Compare a current detector with a saved per-game index on a date range.

This reports differences in emitted candidates, not classification accuracy.
Only public rows are passed to the detector and HTML hashes are checked.
"""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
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
from analyze_critical_corpus import score

CORPUS = ROOT / "AppData/parser-corpus"
DATABASE = ROOT / "AppData/critical-info/signals.sqlite3"


def key(index, kind, role, targets, level):
    return index, kind, role or "", tuple(targets), level


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-day", required=True)
    parser.add_argument("--to-day", required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        first, last = date.fromisoformat(args.from_day), date.fromisoformat(args.to_day)
    except ValueError:
        parser.error("dates must be YYYY-MM-DD")
    if first.isoformat() != args.from_day or last.isoformat() != args.to_day or first > last:
        parser.error("dates must be ordered YYYY-MM-DD")
    detector_path = ROOT / "source/core/critical_info.py"
    current_hash = sha256(detector_path.read_bytes()).hexdigest()
    additions, removals = Counter(), Counter()
    samples = defaultdict(list)
    with closing(sqlite3.connect(DATABASE.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        metadata = dict(db.execute("SELECT key,value FROM metadata"))
        games = list(db.execute("SELECT id,sha256,day FROM games WHERE day>=? AND day<=? ORDER BY id", (args.from_day, args.to_day)))
        if not games:
            raise ValueError("No indexed games in the selected range")
        for gid, checksum, _day in games:
            source = CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz"
            html = gzip.decompress(source.read_bytes())
            if sha256(html).hexdigest() != checksum:
                raise ValueError(f"Game {gid} no longer matches the index")
            log = LogPageParser.parse(html)
            if str(log.game_id) != str(gid):
                raise ValueError(f"Game {gid} has an unexpected ID")
            old = {key(i, kind, role, json.loads(targets), level)
                   for i, kind, role, targets, level in db.execute("SELECT source_index,kind,role,targets_json,level FROM signals WHERE game_id=?", (gid,))}
            detector = CriticalInfoDetector(log.players)
            new = {}
            for event in log.events:
                for signal in detector.feed(event):
                    new[key(signal.event_index, signal.kind, signal.role, signal.targets, signal.level)] = signal
            for identity in new.keys() - old:
                signal = new[identity]
                additions[signal.kind] += 1
                samples["added/" + signal.kind].append({"rank": score(gid, signal.event_index, 71), "game_id": gid,
                    "index": signal.event_index, "clock": signal.clock, "actor": signal.actor, "text": signal.text,
                    "role": signal.role, "targets": signal.targets, "reason": signal.reason})
            for identity in old - new.keys():
                index, kind, role, targets, level = identity
                removals[kind] += 1
                event = log.events[index]
                samples["removed/" + kind].append({"rank": score(gid, index, 73), "game_id": gid, "index": index,
                    "clock": event.clock, "actor": event.actor, "text": event.text, "role": role, "targets": targets, "level": level})
    if sha256(detector_path.read_bytes()).hexdigest() != current_hash:
        raise RuntimeError("Detector changed during comparison")
    report = {"from_day": args.from_day, "to_day": args.to_day, "games": len(games),
              "indexed_detector_sha256": metadata["detector_sha256"], "current_detector_sha256": current_hash,
              "added": additions, "removed": removals,
              "samples": {name: sorted(rows, key=lambda x: x["rank"])[:100] for name, rows in samples.items()},
              "note": "Counts are candidate differences; they do not label correctness."}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    print(f"Compared {len(games)} games; wrote {args.report}")


if __name__ == "__main__":
    main()
