"""Measure local detector time on a deterministic sample of saved public events.

This excludes download, HTML parsing, snapshot reconciliation, scheduling and
UI notification time; it is not an end-to-end live latency measurement.
"""

import argparse
from contextlib import closing
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import CriticalInfoDetector
from core.log_parser import LogPageParser
from analyze_critical_corpus import score


def percentile(sorted_values, quantile):
    return sorted_values[min(len(sorted_values) - 1, int((len(sorted_values) - 1) * quantile))]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", type=int, default=500)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.games < 1:
        parser.error("--games must be positive")
    corpus = ROOT / "AppData/parser-corpus"
    detector_path = ROOT / "source/core/critical_info.py"
    parser_path = ROOT / "source/core/log_parser.py"
    detector_hash = sha256(detector_path.read_bytes()).hexdigest()
    parser_hash = sha256(parser_path.read_bytes()).hexdigest()
    with closing(sqlite3.connect((corpus / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        games = list(db.execute("SELECT id, sha256 FROM logs WHERE status='saved'"))
    games.sort(key=lambda row: score(row[0], 0, 0xC17))
    games = games[:args.games]
    durations = []
    for gid, digest in games:
        html = gzip.decompress((corpus / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
        if sha256(html).hexdigest() != digest:
            raise ValueError(f"Game {gid} does not match the manifest")
        log = LogPageParser.parse(html)
        detector = CriticalInfoDetector(log.players)
        for event in log.events:
            started = perf_counter_ns()
            detector.feed(event)
            elapsed = perf_counter_ns() - started
            if not event.night_detail and event.kind in ("chat", "whisper", "phase", "close", "auto_night"):
                durations.append(elapsed)
    if not durations:
        raise ValueError("No eligible public events")
    if sha256(detector_path.read_bytes()).hexdigest() != detector_hash or sha256(parser_path.read_bytes()).hexdigest() != parser_hash:
        raise RuntimeError("Parser or detector changed during benchmark")
    durations.sort()
    report = {"games": len(games), "public_events": len(durations),
              "detector_sha256": detector_hash, "parser_sha256": parser_hash,
              "sample_sha256": sha256("".join(f"{gid}\t{digest}\n" for gid, digest in games).encode()).hexdigest(),
              "microseconds": {"p50": round(percentile(durations, .50) / 1000, 2),
                               "p95": round(percentile(durations, .95) / 1000, 2),
                               "p99": round(percentile(durations, .99) / 1000, 2)},
              "scope": "detector.feed only; excludes network, polling, parsing, monitor and UI"}
    output = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(output + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
