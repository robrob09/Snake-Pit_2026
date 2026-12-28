"""Mine candidate omissions and lexical variants from the saved game corpus.

Final roles and hidden checks are used only for retrospective discovery. They
are neither detector inputs nor ground-truth labels of chat meaning.
"""

import argparse
from collections import Counter, defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from datetime import date
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import ADDRESS, RESULT, SCREEN, CriticalInfoDetector, _plain
from core.log_parser import LogPageParser
from analyze_critical_corpus import score

CORPUS = ROOT / "AppData/parser-corpus"
OUTPUT = ROOT / "AppData/critical-info/discovery-misses.json"
CHECK_SIGNALS = {"check_claim", "possible_check", "weak_check", "check_dispute"}
POLICE = {"commissioner", "sergeant"}


def add(samples, category, gid, event, context, signals, divisor, **extra):
    rank = score(gid, event.index, sum(map(ord, category)))
    if rank % divisor:
        return
    samples[category].append({"rank": rank, "game": gid, "index": event.index, "clock": event.clock,
                              "actor": event.actor, "text": event.text, "context": list(context),
                              "signals": sorted(signals), **extra})


def batch(task):
    ids, all_samples = task
    counts = Counter()
    phrases = Counter()
    missed_phrases = Counter()
    samples = defaultdict(list)
    errors = []
    for gid, checksum, _day in ids:
        path = CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz"
        try:
            data = gzip.decompress(path.read_bytes())
            if sha256(data).hexdigest() != checksum:
                raise ValueError("HTML SHA-256 differs from manifest")
            log = LogPageParser.parse(data)
            if str(log.game_id) != str(gid):
                raise ValueError("Game ID differs from manifest")
        except Exception as exc:
            errors.append([gid, str(exc)])
            continue
        police = {p.name.casefold() for p in log.picture_players if p.role in POLICE}
        detector = CriticalInfoDetector(log.players)
        latest_check = None
        boss_opened = None
        phase = ""
        prior_messages = defaultdict(lambda: deque(maxlen=3))
        context = deque(maxlen=6)
        counts["games"] += 1
        for event in log.events:
            if event.kind == "check" and event.at is not None:
                latest_check = (event.at, event.actor.casefold(), event.target.casefold())
            if event.kind == "phase":
                phase = event.reason
                if phase == "boss":
                    boss_opened = event.at
            found = detector.feed(event)
            signal_kinds = {s.kind for s in found}
            if event.kind == "chat":
                text = _plain(event.text)
                actor = event.actor.casefold()
                if not signal_kinds and SCREEN.search(text):
                    counts["lexical_no_signal"] += 1
                    add(samples, "lexical_no_signal", gid, event, context, signal_kinds, 1 if all_samples else 4000, phase=phase)
                if actor in police and phase == "boss" and boss_opened is not None and event.at is not None and 0 <= event.at - boss_opened <= 15:
                    counts["police_boss_opening_messages"] += 1
                    if not CHECK_SIGNALS.intersection(signal_kinds):
                        counts["police_boss_opening_no_check_signal"] += 1
                        add(samples, "boss_no_check_signal", gid, event, context, signal_kinds, 1 if all_samples else 100, phase=phase)
                if latest_check and actor in police and event.at is not None and 0 <= event.at - latest_check[0] <= 30:
                    if latest_check[2] in {x.casefold() for x in ADDRESS.findall(event.text)}:
                        counts["police_to_recent_checked_target"] += 1
                        phrases[text] += 1
                        if CHECK_SIGNALS.intersection(signal_kinds):
                            counts["police_to_recent_checked_target_with_check_signal"] += 1
                            add(samples, "checked_target_with_check_signal", gid, event, context, signal_kinds, 1 if all_samples else 300, phase=phase)
                        else:
                            counts["police_to_recent_checked_target_without_check_signal"] += 1
                            missed_phrases[text] += 1
                            add(samples, "checked_target_no_check_signal", gid, event, context, signal_kinds, 1 if all_samples else 30, phase=phase)
                prior_messages[actor].append((event, tuple(context), signal_kinds))
            if event.kind in ("jail", "automatic_jail", "death", "timeout", "exit") and event.role in ("commissioner", "sergeant", "doctor", "sheriff", "guard") and event.target and event.at is not None:
                for prior, ctx, kinds in prior_messages[event.target.casefold()]:
                    if prior.at is None or not 0 <= event.at - prior.at <= 15:
                        continue
                    counts["messages_before_role_departure"] += 1
                    if not kinds:
                        counts["messages_before_role_departure_no_signal"] += 1
                        add(samples, "role_departure_no_signal", gid, prior, ctx, kinds, 1 if all_samples else 40,
                            departure_role=event.role, departure_kind=event.kind, seconds_before=event.at-prior.at)
            if event.kind in ("chat", "whisper", "phase", "close", "jail", "death") and not event.night_detail:
                context.append([event.clock, event.kind, event.actor, event.text])
    return counts, phrases, missed_phrases, dict(samples), errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--report", type=Path, default=OUTPUT)
    parser.add_argument("--from-day", help="inclusive game day, YYYY-MM-DD")
    parser.add_argument("--to-day", help="inclusive game day, YYYY-MM-DD")
    parser.add_argument("--all-samples", action="store_true", help="retain up to 2000 examples per category for a selection of at most 2000 games")
    args = parser.parse_args()
    if args.jobs < 1 or args.limit is not None and args.limit < 1:
        parser.error("--jobs and --limit must be positive")
    try:
        first = date.fromisoformat(args.from_day) if args.from_day else None
        last = date.fromisoformat(args.to_day) if args.to_day else None
    except ValueError:
        parser.error("game days must have ISO format YYYY-MM-DD")
    if first and first.isoformat() != args.from_day or last and last.isoformat() != args.to_day or first and last and first > last:
        parser.error("game days must be ordered ISO dates YYYY-MM-DD")
    detector_path = ROOT / "source/core/critical_info.py"
    parser_path = ROOT / "source/core/log_parser.py"
    detector_digest = sha256(detector_path.read_bytes()).hexdigest()
    parser_digest = sha256(parser_path.read_bytes()).hexdigest()
    filters, params = ["status='saved'"], []
    if args.from_day:
        filters.append("day >= ?")
        params.append(args.from_day)
    if args.to_day:
        filters.append("day <= ?")
        params.append(args.to_day)
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        ids = list(db.execute("SELECT id,sha256,day FROM logs WHERE " + " AND ".join(filters) + " ORDER BY id", params))
    if args.limit:
        ids.sort(key=lambda row: score(row[0], 0))
        ids = ids[:args.limit]
    if not ids:
        parser.error("no saved games in the selected range")
    if args.all_samples and len(ids) > 2000:
        parser.error("--all-samples requires at most 2000 selected games")
    parts = [(ids[i:i+100], args.all_samples) for i in range(0, len(ids), 100)]
    counts, phrases, missed_phrases = Counter(), Counter(), Counter()
    samples = defaultdict(list)
    errors = []
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for number, (a, b, c, d, e) in enumerate(pool.map(batch, parts), 1):
            counts.update(a)
            phrases.update(b)
            missed_phrases.update(c)
            errors.extend(e)
            for name, items in d.items():
                samples[name].extend(items)
            if number % 100 == 0 or number == len(parts):
                print(f"Mined {min(number * 100, len(ids))}/{len(ids)} games", flush=True)
    if sha256(detector_path.read_bytes()).hexdigest() != detector_digest or sha256(parser_path.read_bytes()).hexdigest() != parser_digest:
        raise RuntimeError("Parser or detector changed during mining; output is not published")
    dataset = sha256()
    for gid, checksum, day in sorted(ids):
        dataset.update(f"{gid}\t{checksum}\t{day}\n".encode("utf-8"))
    report = {"selected": len(ids), "from_day": args.from_day, "to_day": args.to_day, "all_samples": args.all_samples,
              "dataset_sha256": dataset.hexdigest(), "detector_sha256": detector_digest, "parser_sha256": parser_digest, "counts": counts, "errors": errors,
              "checked_target_phrases": phrases.most_common(500),
              "checked_target_without_check_signal_phrases": missed_phrases.most_common(500),
              "samples": {key: sorted(items, key=lambda x: x["rank"])[:2000 if args.all_samples else 250] for key, items in samples.items()}}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.report.with_name(args.report.name + ".tmp")
    with temporary.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    os.replace(temporary, args.report)
    print(f"Wrote {args.report}; errors: {len(errors)}", flush=True)
    return bool(errors) or counts["games"] != len(ids)


if __name__ == "__main__":
    raise SystemExit(main())
