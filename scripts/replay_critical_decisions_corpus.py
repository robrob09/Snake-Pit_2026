"""Replay every verified HTML game with the frozen local warning prototype."""

import argparse
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import time
import zipfile

from critical_research_data import ARCHIVE, CORPUS, PARSER, ROOT, RUN, dataset_hash, file_hash, html_name, is_public, manifest_rows, write_json
from core.critical_decisions import CriticalDecisionDetector
from core.log_parser import LogPageParser

SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS games(
    id INTEGER PRIMARY KEY, day TEXT, street TEXT, street_code TEXT, constructor INTEGER,
    finished INTEGER, complete INTEGER, sha256 TEXT, public_messages INTEGER,
    signals INTEGER, public_rows INTEGER, high INTEGER, review INTEGER, context INTEGER);
CREATE TABLE IF NOT EXISTS signals(
    id INTEGER PRIMARY KEY, game_id INTEGER NOT NULL, source_index INTEGER NOT NULL, detected_index INTEGER NOT NULL,
    source_at INTEGER, detected_at INTEGER, clock TEXT, actor TEXT, text TEXT, kind TEXT,
    role TEXT, targets_json TEXT, level TEXT, linked_index INTEGER, reason TEXT, target_basis TEXT,
    result_cues_json TEXT, context_json TEXT, origin TEXT, source_phase TEXT);
CREATE TABLE IF NOT EXISTS errors(id INTEGER PRIMARY KEY, error TEXT);
"""

_archive = None


def init_worker(path):
    global _archive
    _archive = zipfile.ZipFile(path)


def json_value(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def batch(rows):
    games, signals, errors = [], [], []
    for gid, checksum, day, *_ in rows:
        try:
            html = gzip.decompress(_archive.read(html_name(gid)))
            if sha256(html).hexdigest() != checksum:
                raise ValueError("HTML SHA-256 mismatch")
            log = LogPageParser.parse(html)
            if log.game_id != str(gid) or not log.complete or not log.is_over:
                raise ValueError("Unexpected or unfinished game")
            detector = CriticalDecisionDetector(())
            roster_seen = False
            public = {event.index: event for event in log.events if is_public(event)}
            context = deque(maxlen=5)
            game_signals = []
            counts = Counter()
            for idx, event in public.items():
                if event.kind == "start" and not roster_seen:
                    detector = CriticalDecisionDetector(log.players)
                    roster_seen = True
                counts["chat"] += event.kind == "chat"
                emitted = detector.feed(event)
                previous = json_value(list(context)) if emitted else ""
                for signal in emitted:
                    if (signal.event_index not in public or signal.event_index > idx or signal.detected_index != idx
                            or signal.linked_index is not None and
                            (signal.linked_index not in public or signal.linked_index > idx)):
                        raise ValueError(f"Signal refers to a hidden or future event at {idx}")
                    if signal.level not in {"high", "review", "context"}:
                        raise ValueError(f"Unknown level: {signal.level}")
                    source = public[signal.event_index]
                    counts[signal.level] += 1
                    game_signals.append((gid, signal.event_index, idx, source.at, event.at, signal.clock,
                                         signal.actor, signal.text, signal.kind, signal.role, json_value(signal.targets),
                                         signal.level, signal.linked_index, signal.reason, signal.target_basis,
                                         json_value([asdict(cue) for cue in signal.result_cues]), previous,
                                         signal.origin, source.phase))
                context.append([event.index, event.clock, event.kind, event.actor, event.text])
            if not roster_seen:
                raise ValueError("Missing public roster")
            games.append((gid, day, log.street, log.street_code, int(log.constructor), int(log.is_over), int(log.complete),
                          checksum, counts["chat"], len(game_signals), len(public), counts["high"], counts["review"], counts["context"]))
            signals.extend(game_signals)
        except Exception as exc:
            errors.append((gid, f"{type(exc).__name__}: {exc}"))
    return games, signals, errors


def run(output, report_path, jobs):
    started = time.monotonic()
    split = json.loads((RUN / "split.json").read_text(encoding="utf-8"))
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as manifest:
        rows = manifest_rows(manifest)
    if dataset_hash(rows) != split["dataset_sha256"] or file_hash(ARCHIVE) != split["archive_sha256"]:
        raise ValueError("Archive or manifest changed")
    immutable = {
        "dataset_sha256": split["dataset_sha256"], "archive_sha256": split["archive_sha256"],
        "parser_sha256": file_hash(PARSER), "detector_sha256": file_hash(ROOT / "source/core/critical_info.py"),
        "decision_sha256": file_hash(ROOT / "source/core/critical_decisions.py"),
        "replay_sha256": file_hash(Path(__file__)), "selected": str(len(rows)),
    }
    with closing(sqlite3.connect(output)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.executescript(SCHEMA)
        previous = dict(db.execute("SELECT key,value FROM metadata"))
        if previous and previous != immutable:
            raise ValueError("Replay index belongs to different inputs")
        with db:
            db.executemany("INSERT OR IGNORE INTO metadata VALUES (?,?)", immutable.items())
        done = {row[0] for row in db.execute("SELECT id FROM games")}
        pending = [row for row in rows if row[0] not in done]
        print(f"Replay: {len(done)} already complete, {len(pending)} to process, jobs={jobs}", flush=True)
        batches = [pending[offset:offset+100] for offset in range(0, len(pending), 100)]
        if batches:
            with ProcessPoolExecutor(max_workers=jobs, initializer=init_worker, initargs=(ARCHIVE,)) as pool:
                for offset in range(0, len(batches), 2*jobs):
                    for games, signals, errors in pool.map(batch, batches[offset:offset+2*jobs]):
                        with db:
                            db.executemany("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", games)
                            db.executemany("""INSERT INTO signals(game_id,source_index,detected_index,source_at,detected_at,
                                clock,actor,text,kind,role,targets_json,level,linked_index,reason,target_basis,
                                result_cues_json,context_json,origin,source_phase) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", signals)
                            db.executemany("DELETE FROM errors WHERE id=?", [(row[0],) for row in games])
                            db.executemany("INSERT OR REPLACE INTO errors VALUES (?,?)", errors)
                        before = len(done)
                        done.update(row[0] for row in games)
                        if before//5000 != len(done)//5000 or errors:
                            print(f"Replayed {len(done)}/{len(rows)} games in {time.monotonic()-started:.0f}s; errors in batch {len(errors)}", flush=True)
        missing = {row[0] for row in rows} - done
        errors = list(db.execute("SELECT id,error FROM errors ORDER BY id"))
        totals = db.execute("SELECT count(*),sum(public_rows),sum(public_messages),sum(signals),sum(high),sum(review),sum(context) FROM games").fetchone()
        # Indexes are created once the full run has finished; interruptions are
        # resumable without repeatedly rebuilding large secondary indexes.
        if not missing and not errors:
            db.execute("CREATE INDEX IF NOT EXISTS signals_game ON signals(game_id,source_index)")
            db.execute("CREATE INDEX IF NOT EXISTS signals_kind ON signals(kind,game_id)")
            db.commit()
        actual_signals = db.execute("SELECT count(*) FROM signals").fetchone()[0]
        integrity = db.execute("PRAGMA quick_check").fetchone()[0]
        fields = ("games", "public_rows", "public_messages", "signals", "high", "review", "context")
        counts = dict(zip(fields, totals))
        counts.update({f"{level}/{kind}": count for level, kind, count in db.execute(
            "SELECT level,kind,count(*) FROM signals GROUP BY 1,2")})
        year_counts = [dict(zip(("year","games","high","review","context"), item)) for item in db.execute(
            "SELECT substr(day,1,4),count(*),sum(high),sum(review),sum(context) FROM games GROUP BY 1 ORDER BY 1")]
        phase_counts = [dict(zip(("phase","level","count"), item)) for item in db.execute(
            "SELECT source_phase,level,count(*) FROM signals GROUP BY 1,2 ORDER BY 1,2")]
        index_report = json.loads((RUN / "public-index-report.json").read_text(encoding="utf-8"))
        expected_public = sum(index_report[name]["public_rows"] for name in ("public-work","public-sealed"))
        expected_chats = sum(index_report[name]["chats"] for name in ("public-work","public-sealed"))
        good = (not missing and not errors and len(done)==len(rows) and integrity=="ok"
                and counts["signals"]==actual_signals==counts["high"]+counts["review"]+counts["context"]
                and counts["public_rows"]==expected_public and counts["public_messages"]==expected_chats)
        if file_hash(ROOT / "source/core/critical_decisions.py") != immutable["decision_sha256"]:
            raise ValueError("Detector changed during replay")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    result = {**immutable, "generated_utc": datetime.now(timezone.utc).isoformat(), "index": str(output),
              "counts": counts, "years": year_counts, "phases": phase_counts,
              "expected_public_rows": expected_public, "expected_chats": expected_chats,
              "missing_ids": sorted(missing), "errors": errors, "integrity": integrity,
              "verified": good, "elapsed_seconds": round(time.monotonic()-started, 2)}
    write_json(report_path, result)
    print(json.dumps({key: result[key] for key in ("verified","counts","elapsed_seconds")}, ensure_ascii=False))
    if not good:
        raise ValueError("Replay validation failed; missing games can be retried")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=10)
    parser.add_argument("--out", type=Path, default=RUN / "final-signals.sqlite3")
    parser.add_argument("--report", type=Path, default=RUN / "final-corpus-analysis.json")
    args = parser.parse_args()
    run(args.out, args.report, args.jobs)
