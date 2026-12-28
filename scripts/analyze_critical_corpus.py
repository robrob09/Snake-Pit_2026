"""Replay public messages in every saved game and collect discovery statistics.

Final roles and hidden checks are used only for explicitly named statistical
proxies, never as input to the detector. They do not label a message as true.
"""

import argparse
from collections import Counter, defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import ADDRESS, RESULT, CriticalInfoDetector, _plain
from core.log_parser import LogPageParser

CORPUS = ROOT / "AppData" / "parser-corpus"
OUTPUT = ROOT / "AppData" / "critical-info" / "corpus-analysis.json"
POLICE = {"commissioner", "sergeant"}
CHECK_SIGNALS = {"check_claim", "possible_check", "weak_check"}
DB_SCHEMA = """
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE games(
    id INTEGER PRIMARY KEY, day TEXT, street TEXT, street_code TEXT,
    constructor INTEGER NOT NULL, finished INTEGER NOT NULL, complete INTEGER NOT NULL,
    sha256 TEXT NOT NULL, public_messages INTEGER NOT NULL, signals INTEGER NOT NULL
);
CREATE TABLE signals(
    id INTEGER PRIMARY KEY, game_id INTEGER NOT NULL, source_index INTEGER NOT NULL,
    detected_index INTEGER NOT NULL, source_at INTEGER, detected_at INTEGER, clock TEXT,
    actor TEXT, text TEXT, kind TEXT NOT NULL, role TEXT, targets_json TEXT,
    level TEXT, linked_index INTEGER, reason TEXT, target_basis TEXT, result_cues_json TEXT, context_json TEXT,
    FOREIGN KEY(game_id) REFERENCES games(id)
);
"""


def bucket(seconds):
    for boundary in (2, 5, 10, 15, 30, 60):
        if seconds <= boundary:
            return str(boundary)
    return "over_60"


def score(gid, index, salt=0):
    value = (gid * 0x9E3779B185EBCA87 + index * 0xC2B2AE3D27D4EB4F + salt) & ((1 << 64) - 1)
    value ^= value >> 30
    value = (value * 0xBF58476D1CE4E5B9) & ((1 << 64) - 1)
    value ^= value >> 27
    value = (value * 0x94D049BB133111EB) & ((1 << 64) - 1)
    return value ^ (value >> 31)


def add_example(samples, key, gid, event, context, **extra):
    # Deterministic small samples, independent of manifest ordering.
    rank = score(gid, event.index, sum(map(ord, key)))
    if rank % 997:
        return
    rows = samples[key]
    if len(rows) < 30:
        rows.append({"rank": rank, "game": gid, "index": event.index, "clock": event.clock,
                     "actor": event.actor, "text": event.text, "context": list(context), **extra})


def analyze_batch(batch):
    rows, store_events = batch
    counts = Counter()
    since = defaultdict(Counter)
    before = defaultdict(Counter)
    since_by_boundary = defaultdict(Counter)
    before_by_boundary = defaultdict(Counter)
    samples = defaultdict(list)
    game_rows = []
    signal_rows = []
    errors = []
    for gid, digest, day in rows:
        path = CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz"
        try:
            data = gzip.decompress(path.read_bytes())
            if sha256(data).hexdigest() != digest:
                raise ValueError("HTML SHA-256 differs from manifest")
            log = LogPageParser.parse(data)
            if log.game_id != str(gid):
                raise ValueError("game ID differs from manifest")
        except Exception as exc:
            errors.append([gid, str(exc)])
            continue
        counts["games"] += 1
        counts["complete_games"] += bool(log.complete)
        counts["finished_games"] += bool(log.is_over)
        counts["coverage/street/" + (log.street_code or "unknown")] += 1
        counts["coverage/year/" + (day[:4] if day else "unknown")] += 1
        counts["coverage/constructor/" + str(int(log.constructor))] += 1
        police = {p.name.casefold() for p in log.picture_players if p.role in POLICE}
        detector = CriticalInfoDetector(log.players)
        latest_boundary = None
        latest_boundary_kind = ""
        phase = ""
        latest_check = None
        waiting_whispers = []
        local_kinds = set()
        context = deque(maxlen=5)
        game_public_messages = 0
        game_signals = 0
        for event in log.events:
            counts["events"] += 1
            if event.kind == "check" and event.at is not None:
                latest_check = (event.at, event.actor.casefold(), event.target.casefold())
            if event.kind == "phase":
                phase = event.reason
            is_boundary = event.kind in ("phase", "close", "auto_night") and event.at is not None and not event.night_detail and not (event.kind == "phase" and event.reason == "prepare")
            if is_boundary:
                boundary_kind = event.reason if event.kind == "phase" else event.kind
                for at, is_police, same_target in waiting_whispers:
                    delta = event.at - at
                    if 0 <= delta <= 3600:
                        for item in (before[bucket(delta)], before_by_boundary[(boundary_kind, bucket(delta))]):
                            item["all"] += 1
                            item["final_police"] += is_police
                            item["police_to_recent_checked_target"] += same_target
                waiting_whispers = []
                latest_boundary = event.at
                latest_boundary_kind = boundary_kind
            if event.kind == "chat":
                counts["public_messages"] += 1
                game_public_messages += 1
            elif event.kind == "private_chat":
                counts["private_rows_excluded"] += 1
            elif event.kind == "whisper":
                counts["whisper_system_rows"] += 1
                if phase and phase != "prepare" and event.actor and event.target and event.actor.casefold() != event.target.casefold() and event.at is not None:
                    is_police = event.actor.casefold() in police
                    same_target = bool(is_police and latest_check and 0 <= event.at - latest_check[0] <= 30 and event.target.casefold() == latest_check[2])
                    waiting_whispers.append((event.at, is_police, same_target))
                    if latest_boundary is not None and event.at >= latest_boundary:
                        interval = bucket(event.at - latest_boundary)
                        for item in (since[interval], since_by_boundary[(latest_boundary_kind, interval)]):
                            item["all"] += 1
                            item["final_police"] += is_police
                            item["police_to_recent_checked_target"] += same_target
            found = detector.feed(event)
            game_signals += len(found)
            context_json = json.dumps(list(context), ensure_ascii=False, separators=(",", ":")) if store_events and found else ""
            for signal in found:
                counts["signal/" + signal.kind] += 1
                counts["signal_level/" + signal.level] += 1
                if signal.role:
                    counts["signal_role/" + signal.kind + "/" + signal.role] += 1
                local_kinds.add(signal.kind)
                if store_events:
                    source = log.events[signal.event_index]
                    cue_json = json.dumps([{"text": cue.text, "family": cue.family, "negated": cue.negated,
                                            "start": cue.start, "end": cue.end} for cue in signal.result_cues],
                                          ensure_ascii=False, separators=(",", ":"))
                    signal_rows.append((gid, signal.event_index, signal.detected_index, source.at, event.at,
                                        signal.clock, signal.actor, signal.text, signal.kind, signal.role,
                                        json.dumps(signal.targets, ensure_ascii=False), signal.level,
                                        signal.linked_index, signal.reason, signal.target_basis, cue_json, context_json))
                add_example(samples, "signal/" + signal.kind, gid, event, context,
                            detected_index=signal.detected_index, source_index=signal.event_index,
                            source_actor=signal.actor, source_text=signal.text, source_clock=signal.clock,
                            role=signal.role, targets=signal.targets, level=signal.level, reason=signal.reason,
                            target_basis=signal.target_basis,
                            result_cues=[{"text": cue.text, "family": cue.family, "negated": cue.negated} for cue in signal.result_cues])
            if event.kind == "chat":
                if not found:
                    add_example(samples, "no_signal", gid, event, context, phase=phase)
                if event.actor.casefold() in police and phase == "boss" and latest_boundary is not None and event.at is not None and 0 <= event.at - latest_boundary <= 15:
                    counts["proxy/police_boss_first_15s_messages"] += 1
                    if found:
                        counts["proxy/police_boss_first_15s_with_signal"] += 1
                    add_example(samples, "police_boss_first_15s", gid, event, context,
                                signal_kinds=[s.kind for s in found])
                    plain = _plain(event.text)
                    target = latest_check[2] if latest_check and 0 <= event.at - latest_check[0] <= 30 else ""
                    has_target = target and (target in [name.casefold() for name in ADDRESS.findall(event.text)] or target in plain.casefold())
                    if has_target and RESULT.search(plain):
                        counts["proxy/recent_checked_target_and_result"] += 1
                        counts["proxy/recent_checked_target_and_result_signaled"] += bool(found)
                        counts["proxy/recent_checked_target_and_result_check_signal"] += any(s.kind in CHECK_SIGNALS for s in found)
            if event.kind in ("chat", "whisper", "phase", "close", "jail", "death") and not event.night_detail:
                context.append([event.clock, event.kind, event.actor, event.text])
        for kind in local_kinds:
            counts["games_with/" + kind] += 1
        if store_events:
            game_rows.append((gid, day, log.street, log.street_code, int(log.constructor), int(log.is_over),
                              int(log.complete), digest, game_public_messages, game_signals))
    return (counts, dict(since), dict(before), dict(since_by_boundary), dict(before_by_boundary),
            dict(samples), game_rows, signal_rows, errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--report", type=Path, default=OUTPUT)
    parser.add_argument("--events-db", type=Path, help="write an indexed local SQLite database of all candidates")
    args = parser.parse_args()
    if args.jobs < 1 or args.limit is not None and args.limit < 1:
        parser.error("--jobs and --limit must be positive")
    detector_path = ROOT / "source/core/critical_info.py"
    parser_path = ROOT / "source/core/log_parser.py"
    detector_digest = sha256(detector_path.read_bytes()).hexdigest()
    parser_digest = sha256(parser_path.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        counts_by_status = dict(db.execute("SELECT status, count(*) FROM logs GROUP BY status"))
        date_range = db.execute("SELECT min(day), max(day) FROM logs WHERE status='saved'").fetchone()
        selection = list(db.execute("SELECT id, sha256, day FROM logs WHERE status='saved' ORDER BY id"))
    if args.limit:
        selection.sort(key=lambda row: score(row[0], 0))
        selection = selection[:args.limit]
    dataset_hash = sha256()
    for gid, digest, day in sorted(selection):
        dataset_hash.update(f"{gid}\t{digest}\t{day}\n".encode("utf-8"))
    dataset_digest = dataset_hash.hexdigest()
    batches = [(selection[i:i + 100], bool(args.events_db)) for i in range(0, len(selection), 100)]
    started = time.monotonic()
    counts = Counter()
    since = defaultdict(Counter)
    before = defaultdict(Counter)
    since_by_boundary = defaultdict(Counter)
    before_by_boundary = defaultdict(Counter)
    samples = defaultdict(list)
    errors = []
    result_db = None
    partial_db = None
    try:
        if args.events_db:
            args.events_db.parent.mkdir(parents=True, exist_ok=True)
            partial_db = args.events_db.with_name(args.events_db.name + ".part")
            if partial_db.exists():
                raise FileExistsError(f"Partial events database already exists: {partial_db}")
            result_db = sqlite3.connect(partial_db)
            result_db.execute("PRAGMA journal_mode=OFF")
            result_db.execute("PRAGMA synchronous=OFF")
            result_db.executescript(DB_SCHEMA)
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            for done, (part, after_part, before_part, after_by_kind, before_by_kind,
                       part_samples, game_rows, signal_rows, problems) in enumerate(pool.map(analyze_batch, batches), 1):
                counts.update(part)
                errors.extend(problems)
                for target, source in ((since, after_part), (before, before_part),
                                       (since_by_boundary, after_by_kind), (before_by_boundary, before_by_kind)):
                    for name, items in source.items():
                        target[name].update(items)
                for name, examples in part_samples.items():
                    samples[name].extend(examples)
                if result_db:
                    result_db.executemany("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,?)", game_rows)
                    result_db.executemany("INSERT INTO signals(game_id,source_index,detected_index,source_at,detected_at,clock,actor,text,kind,role,targets_json,level,linked_index,reason,target_basis,result_cues_json,context_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", signal_rows)
                    if done % 20 == 0:
                        result_db.commit()
                if done % 10 == 0 or done == len(batches):
                    print(f"Analyzed {min(done * 100, len(selection))}/{len(selection)} games in {time.monotonic() - started:.0f}s", flush=True)
        if sha256(detector_path.read_bytes()).hexdigest() != detector_digest or sha256(parser_path.read_bytes()).hexdigest() != parser_digest:
            raise RuntimeError("Parser or detector changed during the run; output is not published")
        if errors or counts["games"] != len(selection):
            raise RuntimeError(f"Corpus analysis incomplete: {len(errors)} errors, {counts['games']}/{len(selection)} games")
        if result_db:
            metadata = {"dataset_sha256": dataset_digest, "detector_sha256": detector_digest,
                        "parser_sha256": parser_digest, "selected": str(len(selection)),
                        "generated_at_utc": datetime.now(timezone.utc).isoformat()}
            result_db.executemany("INSERT INTO metadata VALUES (?,?)", metadata.items())
            result_db.execute("CREATE INDEX signals_game ON signals(game_id, source_index)")
            result_db.execute("CREATE INDEX signals_kind ON signals(kind, game_id)")
            result_db.commit()
            n_games = result_db.execute("SELECT count(*) FROM games").fetchone()[0]
            n_signals = result_db.execute("SELECT count(*) FROM signals").fetchone()[0]
            expected_signals = sum(value for key, value in counts.items() if key.startswith("signal/"))
            if n_games != len(selection) or n_signals != expected_signals or result_db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Candidate database failed validation")
            result_db.close()
            result_db = None
            os.replace(partial_db, args.events_db)
    finally:
        if result_db:
            result_db.close()
    report = {"generated_at_utc": datetime.now(timezone.utc).isoformat(), "manifest_status": counts_by_status,
              "manifest_day_range": date_range,
              "detector_sha256": detector_digest, "parser_sha256": parser_digest,
              "dataset_sha256": dataset_digest, "events_db": str(args.events_db) if args.events_db else None,
              "selected": len(selection), "elapsed_seconds": round(time.monotonic() - started, 2),
              "counts": counts, "whispers_after_previous_boundary_seconds_le": since,
              "whispers_before_next_boundary_seconds_le": before,
              "whispers_after_by_boundary": [{"boundary": name[0], "seconds_le": name[1], **values} for name, values in sorted(since_by_boundary.items())],
              "whispers_before_by_boundary": [{"boundary": name[0], "seconds_le": name[1], **values} for name, values in sorted(before_by_boundary.items())],
              "samples": {key: sorted(items, key=lambda x: x["rank"])[:100] for key, items in samples.items()},
              "errors": errors}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.report.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(args.report)
    print(f"Wrote {args.report}; errors: {len(errors)}", flush=True)
    return bool(errors) or counts["games"] != len(selection)


if __name__ == "__main__":
    raise SystemExit(main())
