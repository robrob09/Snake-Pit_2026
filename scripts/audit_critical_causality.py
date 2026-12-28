"""Check that hidden archive rows do not alter public detector signals.

Each selected finished game is replayed twice, once with all parsed rows and
once without hidden night details or private-chat rows. This tests that those
rows cannot influence the detector; it is not an accuracy or recall test.
"""

import argparse
from contextlib import closing
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import CriticalInfoDetector
from core.log_parser import LogPageParser
from analyze_critical_corpus import score

CORPUS = ROOT / "AppData/parser-corpus"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--games", type=int, default=500)
    ap.add_argument("--seed", type=int, default=20261222)
    ap.add_argument("--report", type=Path, default=ROOT / "AppData/critical-info/causality-audit.json")
    args = ap.parse_args()
    if args.games < 1:
        ap.error("--games must be positive")
    detector_path, parser_path = ROOT / "source/core/critical_info.py", ROOT / "source/core/log_parser.py"
    detector_hash, parser_hash = sha256(detector_path.read_bytes()).hexdigest(), sha256(parser_path.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id,sha256 FROM logs WHERE status='saved' ORDER BY id").fetchall()
    rows.sort(key=lambda row: score(row[0], 0, args.seed))
    chosen = rows[:args.games]
    if not chosen:
        raise ValueError("No saved games to audit")
    sample_hash, public_events, hidden_rows, signal_count = sha256(), 0, 0, 0
    errors = []
    for number, (gid, expected) in enumerate(chosen, 1):
        sample_hash.update(f"{gid}\t{expected}\n".encode())
        raw = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
        if sha256(raw).hexdigest() != expected:
            raise ValueError(f"HTML SHA-256 mismatch: {gid}")
        log = LogPageParser.parse(raw)
        if log.game_id != str(gid):
            raise ValueError(f"Game ID mismatch: {gid}")
        full, visible = CriticalInfoDetector(log.players), CriticalInfoDetector(log.players)
        for event in log.events:
            all_signals = full.feed(event)
            hidden = event.night_detail or event.kind == "private_chat"
            visible_signals = () if hidden else visible.feed(event)
            hidden_rows += hidden
            public_events += not hidden
            signal_count += len(all_signals)
            if all_signals != visible_signals:
                errors.append({"game_id": gid, "index": event.index, "kind": event.kind,
                               "hidden": hidden, "all": repr(all_signals), "visible": repr(visible_signals)})
                if len(errors) >= 20:
                    break
        if len(errors) >= 20:
            break
        if number % 100 == 0:
            print(f"Audited {number}/{len(chosen)} games", flush=True)
    if sha256(detector_path.read_bytes()).hexdigest() != detector_hash or sha256(parser_path.read_bytes()).hexdigest() != parser_hash:
        raise RuntimeError("Parser or detector changed during audit")
    report = {"games_selected": len(chosen), "games_processed": number, "sample_sha256": sample_hash.hexdigest(),
              "detector_sha256": detector_hash, "parser_sha256": parser_hash, "public_events": public_events,
              "hidden_rows_filtered": hidden_rows, "signals_compared": signal_count, "errors": errors,
              "note": "Tests influence of hidden parsed rows on public output; not recall, precision or network latency."}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.report.with_suffix(args.report.suffix + ".tmp")
    with tmp.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    os.replace(tmp, args.report)
    print(f"Compared {report['games_processed']} games, {hidden_rows} hidden rows, {len(errors)} mismatches")
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
