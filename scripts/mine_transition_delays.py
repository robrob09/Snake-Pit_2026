"""Measure exact transition and whisper offsets in saved games.

Final roles are a retrospective discovery proxy, not a label for whisper
contents, and are never fed into the live detector.
"""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.log_parser import LogPageParser
from analyze_critical_corpus import CORPUS, score


def inspect_game(row):
    gid, digest = row
    html = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
    if sha256(html).hexdigest() != digest:
        raise ValueError(f"Game {gid} does not match the manifest")
    log = LogPageParser.parse(html)
    police = {p.name.casefold() for p in log.picture_players if p.role in {"commissioner", "sergeant"}}
    close_to_phase, before, before_police, after, after_police = (Counter() for _ in range(5))
    pending_close = None
    pending_whispers = []
    previous_boundary = None
    phase = ""
    for event in log.events:
        if event.night_detail or event.kind == "private_chat":
            continue
        if event.kind == "phase":
            phase = event.reason
        boundary = event.at is not None and (event.kind in ("close", "auto_night") or event.kind == "phase" and event.reason != "prepare")
        if boundary:
            for at, is_police in pending_whispers:
                seconds = event.at - at
                if 0 <= seconds <= 30:
                    before[seconds] += 1
                    before_police[seconds] += is_police
            pending_whispers = []
            if event.kind == "close":
                pending_close = event.at
            elif pending_close is not None:
                seconds = event.at - pending_close
                if 0 <= seconds <= 120:
                    close_to_phase[seconds] += 1
                pending_close = None
            previous_boundary = event.at
        elif event.kind == "whisper" and phase and phase != "prepare" and event.at is not None and event.actor and event.target and event.actor.casefold() != event.target.casefold():
            is_police = event.actor.casefold() in police
            pending_whispers.append((event.at, is_police))
            if previous_boundary is not None:
                seconds = event.at - previous_boundary
                if 0 <= seconds <= 30:
                    after[seconds] += 1
                    after_police[seconds] += is_police
    return close_to_phase, before, before_police, after, after_police


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", type=int, default=3000)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--report", type=Path, default=ROOT / "AppData/critical-info/transition-delays.json")
    args = parser.parse_args()
    if args.games < 1 or args.jobs < 1:
        parser.error("--games and --jobs must be positive")
    parser_path = ROOT / "source/core/log_parser.py"
    parser_hash = sha256(parser_path.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        games = list(db.execute("SELECT id,sha256 FROM logs WHERE status='saved'"))
    games.sort(key=lambda row: score(row[0], 0, 0xD17))
    games = games[:args.games]
    totals = [Counter() for _ in range(5)]
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for done, counters in enumerate(pool.map(inspect_game, games, chunksize=40), 1):
            for total, part in zip(totals, counters):
                total.update(part)
            if done % 1000 == 0:
                print(f"Measured {done}/{len(games)} games", flush=True)
    if sha256(parser_path.read_bytes()).hexdigest() != parser_hash:
        raise RuntimeError("Parser changed during measurement")
    result = {"games": len(games), "parser_sha256": parser_hash,
              "sample_sha256": sha256("".join(f"{gid}\t{digest}\n" for gid, digest in games).encode()).hexdigest(),
              "close_to_next_phase_seconds": totals[0], "whispers_before_next_boundary": totals[1],
              "before_final_police": totals[2], "whispers_after_previous_boundary": totals[3],
              "after_final_police": totals[4],
              "note": "Role of sender is retrospective and does not reveal whisper contents."}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {args.report}", flush=True)


if __name__ == "__main__":
    main()
