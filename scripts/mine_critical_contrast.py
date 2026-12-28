"""Contrast short addressed phrases around transitions across all saved games.

The positive group is a discovery proxy using archive-only information; the
control group is not labelled negative. Counts and lifts are descriptive,
not estimates of recall, precision or the meaning of individual messages.
"""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import ADDRESS, _plain
from core.log_parser import LogPageParser

CORPUS = ROOT / "AppData/parser-corpus"
OUTPUT = ROOT / "AppData/critical-info/phrase-contrast.json"
WORDS = re.compile(r"[a-zа-я0-9]+", re.I)
POLICE = {"commissioner", "sergeant"}


def interval(seconds):
    return "0-5" if seconds <= 5 else "6-15" if seconds <= 15 else "16-30"


def terms(text):
    words = [x for x in WORDS.findall(_plain(text)) if len(x) <= 25]
    if not 1 <= len(words) <= 5:
        return ()
    return tuple(set(words + [words[i] + " " + words[i + 1] for i in range(len(words) - 1)]))


def summarize_strata(totals, counts, strata, word):
    proxy = sum(counts[0][(group, word)] for group in strata)
    control = sum(counts[1][(group, word)] for group in strata)
    expected = sum(totals[0][group] * (counts[1][(group, word)] + 0.5) / (totals[1][group] + 1) for group in strata)
    return {"proxy_game_strata": proxy, "control_game_strata": control,
            "proxy_total": sum(totals[0][group] for group in strata),
            "control_total": sum(totals[1][group] for group in strata),
            "expected_under_controls": round(expected, 2),
            "descriptive_lift": round((proxy + 0.5) / (expected + 0.5), 2) if strata else None}


def batch(ids):
    totals = (Counter(), Counter())
    counts = (Counter(), Counter())
    examples = defaultdict(list)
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
        phase = ""
        boundary = None
        last_check = None
        per_game = (defaultdict(set), defaultdict(set))
        for event in log.events:
            if event.kind == "check" and event.at is not None:
                last_check = (event.at, event.target.casefold())
            if event.kind == "phase":
                phase = event.reason
            if event.kind in ("phase", "close", "auto_night") and event.at is not None and not event.night_detail and not (event.kind == "phase" and event.reason == "prepare"):
                boundary = event.at
            if event.kind != "chat" or event.at is None or boundary is None or not 0 <= event.at - boundary <= 30:
                continue
            addresses = {name.casefold() for name in ADDRESS.findall(event.text)}
            if not addresses:
                continue
            values = terms(event.text)
            if not values:
                continue
            actor_is_police = event.actor.casefold() in police
            positive = (actor_is_police and last_check is not None and 0 <= event.at - last_check[0] <= 30
                        and last_check[1] in addresses)
            if not positive and actor_is_police:
                continue
            group = 0 if positive else 1
            stratum = (log.street_code or "unknown", phase or "unknown", interval(event.at - boundary))
            per_game[group][stratum].update(values)
            if positive:
                for value in values:
                    if len(examples[value]) < 2:
                        examples[value].append([gid, event.clock, event.actor, event.text])
        for group in (0, 1):
            for stratum, values in per_game[group].items():
                totals[group][stratum] += 1
                for value in values:
                    counts[group][(stratum, value)] += 1
    return totals, counts, dict(examples), errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--report", type=Path, default=OUTPUT)
    args = parser.parse_args()
    if args.jobs < 1 or args.limit is not None and args.limit < 1:
        parser.error("--jobs and --limit must be positive")
    detector_path = ROOT / "source/core/critical_info.py"
    parser_path = ROOT / "source/core/log_parser.py"
    detector_hash = sha256(detector_path.read_bytes()).hexdigest()
    parser_hash = sha256(parser_path.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        ids = list(db.execute("SELECT id,sha256,day FROM logs WHERE status='saved' ORDER BY id"))
    if args.limit:
        ids.sort(key=lambda row: (row[0] * 2654435761) % 2147483647)
        ids = ids[:args.limit]
    parts = [ids[i:i+500] for i in range(0, len(ids), 500)]
    totals = (Counter(), Counter())
    counts = (Counter(), Counter())
    examples = defaultdict(list)
    errors = []
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for i, (part_totals, part_counts, part_examples, problems) in enumerate(pool.map(batch, parts), 1):
            for group in (0, 1):
                totals[group].update(part_totals[group])
                counts[group].update(part_counts[group])
            for value, rows in part_examples.items():
                examples[value].extend(rows[:max(0, 5 - len(examples[value]))])
            errors.extend(problems)
            if i % 20 == 0 or i == len(parts):
                print(f"Contrasted {min(i * 500, len(ids))}/{len(ids)} games", flush=True)
    if errors or sha256(detector_path.read_bytes()).hexdigest() != detector_hash or sha256(parser_path.read_bytes()).hexdigest() != parser_hash:
        raise RuntimeError(f"Mining incomplete or code changed; {len(errors)} errors")
    comparable = {key for key in totals[0] if totals[0][key] and totals[1][key]}
    vocabulary = {word for (stratum, word), n in counts[0].items() if stratum in comparable and n}
    results = []
    for word in vocabulary:
        summary = summarize_strata(totals, counts, comparable, word)
        if summary["proxy_game_strata"] < 10:
            continue
        intervals = {window: summarize_strata(totals, counts, [group for group in comparable if group[2] == window], word)
                     for window in ("0-5", "6-15", "16-30")}
        results.append({"term": word, **summary, "by_interval": intervals, "examples": examples[word]})
    results.sort(key=lambda item: (-item["descriptive_lift"], -item["proxy_game_strata"], item["term"]))
    dataset = sha256()
    for gid, checksum, day in sorted(ids):
        dataset.update(f"{gid}\t{checksum}\t{day}\n".encode("utf-8"))
    report = {"games_selected": len(ids), "dataset_sha256": dataset.hexdigest(), "detector_sha256": detector_hash, "parser_sha256": parser_hash,
              "proxy_game_strata": sum(totals[0][key] for key in comparable),
              "control_game_strata": sum(totals[1][key] for key in comparable),
              "comparable_strata": len(comparable), "ranking": results, "errors": errors}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.report.with_name(args.report.name + ".tmp")
    with temporary.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    os.replace(temporary, args.report)
    print(f"Wrote {args.report}; {len(results)} terms with at least 10 proxy game-strata", flush=True)


if __name__ == "__main__":
    main()
