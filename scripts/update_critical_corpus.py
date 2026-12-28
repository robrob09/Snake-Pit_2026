"""Append new corpus games to a matching complete critical-information index.

Previously indexed games must be unchanged and the parser, detector, report,
and SQLite metadata must match. The new database is built as a SQLite backup
and replaces the old one only after the new games and aggregate counts pass
validation. Changed or removed games require a full replay instead.
"""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import time

import analyze_critical_corpus as analysis

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "AppData/critical-info/signals.sqlite3"


def dataset_digest(rows):
    digest = sha256()
    for gid, checksum, day in sorted(rows):
        digest.update(f"{gid}\t{checksum}\t{day}\n".encode("utf-8"))
    return digest.hexdigest()


def manifest_snapshot(corpus):
    with closing(sqlite3.connect((corpus / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        status = dict(db.execute("SELECT status,count(*) FROM logs GROUP BY status"))
        day_range = db.execute("SELECT min(day),max(day) FROM logs WHERE status='saved'").fetchone()
        rows = list(db.execute("SELECT id,sha256,day FROM logs WHERE status='saved' ORDER BY id"))
    return status, day_range, rows


def verify_base(db, report, rows, detector_hash, parser_hash):
    metadata = dict(db.execute("SELECT key,value FROM metadata"))
    old_rows = list(db.execute("SELECT id,sha256,day FROM games ORDER BY id"))
    old_digest = dataset_digest(old_rows)
    for key, expected in (("detector_sha256", detector_hash), ("parser_sha256", parser_hash),
                          ("dataset_sha256", old_digest), ("selected", str(len(old_rows)))):
        if metadata.get(key) != expected or str(report.get(key)) != expected:
            raise ValueError(f"Existing report/index mismatch: {key}; run a complete replay")
    if report.get("errors") or report.get("counts", {}).get("games") != len(old_rows):
        raise ValueError("Existing report is incomplete; run a complete replay")
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Existing index failed SQLite validation")
    expected_signals = sum(value for key, value in report["counts"].items() if key.startswith("signal/"))
    if db.execute("SELECT count(*) FROM signals").fetchone()[0] != expected_signals:
        raise ValueError("Existing index and report have different signal counts")
    current = {gid: (checksum, day) for gid, checksum, day in rows}
    for gid, checksum, day in old_rows:
        if current.get(gid) != (checksum, day):
            raise ValueError(f"Previously indexed game {gid} changed or disappeared; run a complete replay")
    old_ids = {row[0] for row in old_rows}
    return metadata, old_rows, [row for row in rows if row[0] not in old_ids]


def aggregate_from_report(report):
    counts = Counter(report["counts"])
    simple = []
    for field in ("whispers_after_previous_boundary_seconds_le", "whispers_before_next_boundary_seconds_le"):
        simple.append(defaultdict(Counter, {key: Counter(value) for key, value in report[field].items()}))
    by_boundary = []
    for field in ("whispers_after_by_boundary", "whispers_before_by_boundary"):
        values = defaultdict(Counter)
        for item in report[field]:
            key = (item["boundary"], item["seconds_le"])
            values[key].update({name: value for name, value in item.items() if name not in {"boundary", "seconds_le"}})
        by_boundary.append(values)
    samples = defaultdict(list, {key: list(value) for key, value in report["samples"].items()})
    return counts, simple[0], simple[1], by_boundary[0], by_boundary[1], samples


def merge_batch(aggregate, batch):
    counts, after, before, after_by_kind, before_by_kind, samples = aggregate
    part, part_after, part_before, part_after_kind, part_before_kind, part_samples, _, _, errors = batch
    if errors:
        raise ValueError(f"New games failed analysis: {errors[:5]}")
    counts.update(part)
    for target, source in ((after, part_after), (before, part_before),
                           (after_by_kind, part_after_kind), (before_by_kind, part_before_kind)):
        for key, value in source.items():
            target[key].update(value)
    for key, values in part_samples.items():
        samples[key].extend(values)


def analyze_for_corpus(task):
    corpus, batch = task
    analysis.CORPUS = Path(corpus)
    return analysis.analyze_batch(batch)


def update(corpus, database, report_path, jobs):
    corpus, database, report_path = (Path(path).resolve() for path in (corpus, database, report_path))
    part = database.with_name(database.name + ".incremental.part")
    report_temp = report_path.with_name(report_path.name + ".incremental.tmp")
    if part.exists() or report_temp.exists():
        raise FileExistsError("A previous incremental temporary file exists; inspect it first")
    started = time.monotonic()
    detector_path = ROOT / "source/core/critical_info.py"
    parser_path = ROOT / "source/core/log_parser.py"
    detector_hash = sha256(detector_path.read_bytes()).hexdigest()
    parser_hash = sha256(parser_path.read_bytes()).hexdigest()
    original_report = report_path.read_bytes()
    report = json.loads(original_report)
    original_db_stat = database.stat()
    statuses, day_range, selection = manifest_snapshot(corpus)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as original:
        metadata, old_rows, added = verify_base(original, report, selection, detector_hash, parser_hash)
        if not added:
            print(f"Index already covers all {len(selection)} saved games", flush=True)
            return 0
        with closing(sqlite3.connect(part)) as result_db:
            original.backup(result_db)
            result_db.execute("PRAGMA journal_mode=OFF")
            result_db.execute("PRAGMA synchronous=OFF")
            aggregate = aggregate_from_report(report)
            batches = [(str(corpus), (added[i:i + 25], True)) for i in range(0, len(added), 25)]
            if jobs == 1:
                # This also permits isolated fixture tests without spawned processes.
                results = map(analyze_for_corpus, batches)
                pool = None
            else:
                pool = ProcessPoolExecutor(max_workers=jobs)
                results = pool.map(analyze_for_corpus, batches)
            try:
                for number, batch in enumerate(results, 1):
                    merge_batch(aggregate, batch)
                    result_db.executemany("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,?)", batch[6])
                    result_db.executemany("INSERT INTO signals(game_id,source_index,detected_index,source_at,detected_at,clock,actor,text,kind,role,targets_json,level,linked_index,reason,target_basis,result_cues_json,context_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", batch[7])
                    print(f"Analyzed {min(number * 25, len(added))}/{len(added)} new games", flush=True)
            finally:
                if pool:
                    pool.shutdown(wait=True, cancel_futures=True)
            if sha256(detector_path.read_bytes()).hexdigest() != detector_hash or sha256(parser_path.read_bytes()).hexdigest() != parser_hash:
                raise RuntimeError("Parser or detector changed during update")
            if manifest_snapshot(corpus) != (statuses, day_range, selection):
                raise RuntimeError("Corpus manifest changed during update; old index remains intact")
            counts, after, before, after_by_kind, before_by_kind, samples = aggregate
            if counts["games"] != len(selection):
                raise RuntimeError("Not every saved game was analyzed")
            now = datetime.now(timezone.utc).isoformat()
            digest = dataset_digest(selection)
            metadata.update(dataset_sha256=digest, selected=str(len(selection)), generated_at_utc=now)
            result_db.executemany("INSERT OR REPLACE INTO metadata(key,value) VALUES (?,?)", metadata.items())
            result_db.commit()
            expected_signals = sum(value for key, value in counts.items() if key.startswith("signal/"))
            if (result_db.execute("SELECT count(*) FROM games").fetchone()[0] != len(selection)
                    or result_db.execute("SELECT count(*) FROM signals").fetchone()[0] != expected_signals
                    or result_db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                    or result_db.execute("PRAGMA foreign_key_check").fetchone()):
                raise RuntimeError("Updated candidate index failed validation")
    report.update(generated_at_utc=now, manifest_status=statuses, manifest_day_range=day_range,
                  dataset_sha256=digest, selected=len(selection), counts=counts,
                  elapsed_seconds=round(time.monotonic() - started, 2),
                  whispers_after_previous_boundary_seconds_le=after, whispers_before_next_boundary_seconds_le=before,
                  whispers_after_by_boundary=[{"boundary": k[0], "seconds_le": k[1], **v} for k, v in sorted(after_by_kind.items())],
                  whispers_before_by_boundary=[{"boundary": k[0], "seconds_le": k[1], **v} for k, v in sorted(before_by_kind.items())],
                  samples={key: sorted(values, key=lambda x: x["rank"])[:100] for key, values in samples.items()},
                  errors=[], incremental={"base_dataset_sha256": dataset_digest(old_rows), "added_games": len(added)})
    with report_temp.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    current_stat = database.stat()
    if (current_stat.st_size, current_stat.st_mtime_ns) != (original_db_stat.st_size, original_db_stat.st_mtime_ns) or report_path.read_bytes() != original_report:
        raise RuntimeError("Index or report changed during update; old files were not replaced")
    os.replace(part, database)
    os.replace(report_temp, report_path)
    print(f"Updated {len(added)} games; index now covers {len(selection)} games", flush=True)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=analysis.CORPUS)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--report", type=Path, default=analysis.OUTPUT)
    parser.add_argument("--jobs", type=int, default=4)
    options = parser.parse_args()
    if options.jobs < 1:
        parser.error("--jobs must be positive")
    raise SystemExit(update(options.corpus, options.db, options.report, options.jobs))
