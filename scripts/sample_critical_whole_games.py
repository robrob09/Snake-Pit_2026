"""Draw complete public game timelines for blind, game-disjoint review.

No detector output, final roles, private chat or hidden night rows are included.
Read timelines in order and label using only earlier public context. A reviewer's
judgements on a small sample are exploratory, not proof of overall quality.
"""

import argparse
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
from analyze_critical_corpus import score
from sample_critical_review import reviewed_game_ids

CORPUS = ROOT / "AppData/parser-corpus"


def public_timeline(log):
    """Export only rows available publicly, never roles revealed after the game."""
    return [{"index": event.index, "clock": event.clock, "at": event.at,
             "kind": event.kind, "actor": event.actor, "target": event.target,
             "reason": event.reason, "text": event.text}
            for event in log.events if not event.night_detail and event.kind != "private_chat"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", type=int, default=12)
    parser.add_argument("--seed", type=int, default=20270419)
    parser.add_argument("--from-day")
    parser.add_argument("--to-day")
    parser.add_argument("--exclude-review", type=Path, action="append", default=[])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.games < 1:
        parser.error("--games must be positive")
    if args.out.exists():
        raise FileExistsError(args.out)
    exclusions = reviewed_game_ids(args.exclude_review)
    detector_path = ROOT / "source/core/critical_info.py"
    parser_path = ROOT / "source/core/log_parser.py"
    detector_hash = sha256(detector_path.read_bytes()).hexdigest()
    parser_hash = sha256(parser_path.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id, sha256, day FROM logs WHERE status='saved' ORDER BY id").fetchall()
    dataset_hash = sha256()
    for gid, digest, day in rows:
        dataset_hash.update(f"{gid}\t{digest}\t{day}\n".encode())
    eligible = [row for row in rows if row[0] not in exclusions
                and (not args.from_day or row[2] >= args.from_day)
                and (not args.to_day or row[2] <= args.to_day)]
    eligible.sort(key=lambda row: score(row[0], 0, args.seed))
    if len(eligible) < args.games:
        raise ValueError(f"Only {len(eligible)} eligible games for a sample of {args.games}")
    sample_hash = sha256()
    games = []
    for gid, digest, day in eligible[:args.games]:
        raw = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"HTML SHA-256 mismatch: {gid}")
        log = LogPageParser.parse(raw)
        if log.game_id != str(gid) or not log.complete or not log.is_over:
            raise ValueError(f"Unexpected or incomplete game: {gid}")
        sample_hash.update(f"{gid}\t{digest}\t{day}\n".encode())
        games.append({"game_id": gid, "day": day, "street_code": log.street_code,
                      "reviewed": False, "annotations": [], "events": public_timeline(log)})
    if sha256(detector_path.read_bytes()).hexdigest() != detector_hash or sha256(parser_path.read_bytes()).hexdigest() != parser_hash:
        raise RuntimeError("Parser or detector changed during sampling")
    result = {"dataset_sha256": dataset_hash.hexdigest(), "sample_sha256": sample_hash.hexdigest(),
              "detector_sha256": detector_hash, "parser_sha256": parser_hash,
              "seed": args.seed, "eligible_games": len(eligible), "excluded_game_ids": len(exclusions),
              "excluded_review_files": [str(path) for path in args.exclude_review],
              "from_day": args.from_day, "to_day": args.to_day,
              "instructions": "Read each public timeline in order. Record index, importance (yes/uncertain), meaning and optional target; unlisted chat/whisper rows are negative only when reviewed=true. Do not infer hidden content or use later rows, except that a whisper before a boundary is identifiable only when that boundary occurs.",
              "games": games}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
    print(f"Sampled {len(games)} of {len(eligible)} eligible games; {sum(len(g['events']) for g in games)} public rows")


if __name__ == "__main__":
    main()
