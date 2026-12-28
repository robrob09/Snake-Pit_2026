"""Freeze the archive, reserve whole games and index every public log row.

This offline index deliberately does not import the critical-information
detector. Final roster roles and archived check metadata are research proxies.
They must never be supplied to a live detector.
"""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.log_parser import LogPageParser

CORPUS = ROOT / "AppData/parser-corpus"
ARCHIVE = ROOT / "parser-corpus.zip"
RUN = ROOT / "AppData/critical-info/goal-20261220"
PARSER = ROOT / "source/core/log_parser.py"
MANIFEST_FIELDS = "id,sha256,day,street,constructor,players,result,bytes"
PRIVATE = {"private_chat"}
ADDRESS = re.compile(r"\bto\[([^\]]+)\]", re.I)
ID_PATTERN = re.compile(r"(?<!\d)[0-9]{7}(?!\d)")


def file_hash(path):
    digest = sha256()
    with Path(path).open("rb") as file:
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def manifest_rows(db):
    return list(db.execute(f"SELECT {MANIFEST_FIELDS} FROM logs WHERE status='saved' ORDER BY id"))


def dataset_hash(rows):
    digest = sha256()
    for gid, checksum, day, *_ in rows:
        digest.update(f"{gid}\t{checksum}\t{day}\n".encode())
    return digest.hexdigest()


def html_name(gid):
    return f"parser-corpus/html/{gid // 1000}/{gid}.html.gz"


def verify_archive(path, compare_live=False):
    """Verify every entry, every decompressed HTML hash and the ID sets."""
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="critical-manifest-", dir=RUN) as temporary:
        manifest_path = Path(temporary) / "manifest.sqlite3"
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ValueError("Duplicate ZIP entries")
            manifest_path.write_bytes(archive.read("parser-corpus/manifest.sqlite3"))
            with closing(sqlite3.connect(manifest_path.as_uri() + "?immutable=1", uri=True)) as db:
                integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    raise ValueError(integrity)
                rows = manifest_rows(db)
                days = list(db.execute("SELECT day,status,error FROM days ORDER BY day"))
                statuses = dict(db.execute("SELECT status,count(*) FROM logs GROUP BY status"))
                all_logs = list(db.execute("SELECT * FROM logs ORDER BY id")) if compare_live else None
            expected = {html_name(row[0]) for row in rows}
            actual = {name for name in names if name.startswith("parser-corpus/html/") and not name.endswith("/")}
            if expected != actual:
                raise ValueError(f"ZIP HTML mismatch: {len(expected-actual)} missing, {len(actual-expected)} extra")
            for count, (gid, digest, _, _, _, _, _, size) in enumerate(rows, 1):
                raw = gzip.decompress(archive.read(html_name(gid)))
                if sha256(raw).hexdigest() != digest or len(raw) != size:
                    raise ValueError(f"Manifest SHA-256 or size mismatch for game {gid}")
                if not re.search(rb"<title>[^<]*(?<!\d)" + str(gid).encode() + rb"(?!\d)[^<]*</title>", raw, re.I):
                    raise ValueError(f"HTML title does not contain ID {gid}")
                if count % 20000 == 0:
                    print(f"Verified {count}/{len(rows)} HTML files", flush=True)
            for name in names:
                if name not in actual:
                    archive.read(name)  # CRC, including non-corpus fixtures
        if compare_live:
            with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as live:
                if all_logs != list(live.execute("SELECT * FROM logs ORDER BY id")):
                    raise ValueError("Archived and live logs manifests differ")
                if days != list(live.execute("SELECT day,status,error FROM days ORDER BY day")):
                    raise ValueError("Archived and live day indexes differ")
            local = {int(p.name.split(".")[0]) for p in (CORPUS / "html").glob("*/*.html.gz")}
            if local != {row[0] for row in rows}:
                raise ValueError("Local HTML ID set differs from archive")
    low, high = min(row[2] for row in rows), max(row[2] for row in rows)
    start = datetime.fromisoformat(low).date()
    end = datetime.fromisoformat(high).date()
    indexed_days = {day for day, status, _ in days if status == "saved"}
    expected_days = {(start + timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1)}
    return {
        "verified_utc": datetime.now(timezone.utc).isoformat(),
        "archive": str(path), "archive_sha256": file_hash(path),
        "dataset_sha256": dataset_hash(rows), "games": len(rows),
        "unique_html_sha256": len({row[1] for row in rows}),
        "day_range": [low, high], "day_status": dict(Counter(status for _, status, _ in days)),
        "missing_or_failed_days": sorted(expected_days - indexed_days),
        "log_status": statuses, "html_bytes": sum(row[-1] for row in rows),
        "zip_entries": len(names), "live_manifest_equal": compare_live,
        "elapsed_seconds": round(time.monotonic() - started, 2),
    }


def prior_game_ids(available):
    """Conservatively exclude IDs cited by previous research and tests.

    A previously computed corpus-wide aggregate is not an individual review.
    All IDs in its saved examples are nevertheless excluded, as are unfinished
    review files. Match only seven-digit numbers present in this manifest.
    """
    sources = []
    base = ROOT / "AppData/critical-info"
    sources.extend(base.glob("*.json"))
    sources.extend(base.glob("*.py"))
    sources.extend((ROOT / "docs").glob("*.md"))
    sources.extend((ROOT / "tests").glob("*.py"))
    sources.extend((ROOT / "tests").glob("*.json"))
    sources.extend((ROOT / "scripts").glob("*.py"))
    excluded, counts = set(), {}
    for path in sorted(sources):
        hits = {int(x) for x in ID_PATTERN.findall(path.read_text(encoding="utf-8-sig", errors="replace"))} & available
        if hits:
            counts[path.relative_to(ROOT).as_posix()] = len(hits)
            excluded.update(hits)
    return excluded, counts


def rank(seed, gid, purpose):
    return sha256(f"{seed}/{purpose}/{gid}".encode()).digest()


def reserve(out, seed, per_quarter):
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        rows = manifest_rows(db)
    previous, files = prior_game_ids({row[0] for row in rows})
    if len({row[1] for row in rows}) != len(rows):
        raise ValueError("Duplicate HTML hashes must be grouped before sampling")
    strata = defaultdict(list)
    for row in rows:
        if row[0] not in previous:
            day = row[2]
            strata[f"{day[:4]}Q{(int(day[5:7])-1)//3+1}"].append(row)
    partitions = {"control": [], "reserve": [], "development": [], "rare": []}
    sizes = {}
    used = set()

    def select(group, members, count, stratum):
        pool = [row for row in members if row[0] not in used]
        selected = sorted(pool, key=lambda row: rank(seed, row[0], group + stratum))[:count]
        if len(selected) != count:
            raise ValueError(f"Not enough games in {stratum}")
        for gid, digest, day, street, constructor, players, result, _ in selected:
            partitions[group].append({"game_id": gid, "sha256": digest, "day": day, "street": street,
                                      "constructor": constructor, "players": players, "result": result,
                                      "stratum": stratum, "pool_size": len(pool)})
            used.add(gid)

    for stratum, members in sorted(strata.items()):
        sizes[stratum] = len(members)
        select("control", members, per_quarter, stratum)
        select("reserve", members, per_quarter, stratum)
        select("development", members, 1, stratum)
    eligible = [row for row in rows if row[0] not in previous]
    for name, members in (
        ("ul4", [row for row in eligible if row[3] == "ul4"]),
        ("ul5", [row for row in eligible if row[3] == "ul5"]),
        ("constructor", [row for row in eligible if row[4]]),
        ("large", [row for row in eligible if (row[5] or 0) >= 15]),
    ):
        select("rare", members, 2, name)
    result = {
        "frozen_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_sha256": dataset_hash(rows), "archive_sha256": file_hash(ARCHIVE),
        "parser_sha256": file_hash(PARSER), "seed": seed,
        "eligible": len(eligible), "previous_ids": sorted(previous), "previous_source_counts": files,
        "core_strata_sizes": sizes, "partitions": partitions,
        "method": "Stratified whole games by year-quarter, SHA-256 rank with fixed seed; two per cell by default. Rare metadata-based supplement is separate. Reserve is sealed along with control. No chat or detector output was read for selection.",
    }
    if Path(out).exists():
        raise FileExistsError(out)
    write_json(out, result)
    print(json.dumps({"eligible": len(eligible), "excluded": len(previous),
                      "partitions": {k: len(v) for k, v in partitions.items()},
                      "dataset_sha256": result["dataset_sha256"]}))


SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS games(
    id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL, day TEXT NOT NULL, street TEXT NOT NULL,
    constructor INTEGER NOT NULL, players INTEGER NOT NULL, total_rows INTEGER NOT NULL,
    public_rows INTEGER NOT NULL, chats INTEGER NOT NULL, whispers INTEGER NOT NULL,
    hidden_rows INTEGER NOT NULL, private_rows INTEGER NOT NULL, start_index INTEGER,
    diagnostics TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(
    game_id INTEGER NOT NULL, idx INTEGER NOT NULL, kind TEXT NOT NULL, at INTEGER,
    clock TEXT NOT NULL, turn INTEGER NOT NULL, phase TEXT NOT NULL, actor TEXT NOT NULL,
    target TEXT NOT NULL, role TEXT NOT NULL, reason TEXT NOT NULL, text TEXT NOT NULL,
    final_role_proxy TEXT NOT NULL, previous_boundary INTEGER, next_boundary INTEGER,
    hidden_check_target_proxy TEXT NOT NULL, hidden_check_age INTEGER,
    PRIMARY KEY (game_id,idx)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS errors(id INTEGER PRIMARY KEY, error TEXT NOT NULL);
"""


def is_public(event):
    return not event.night_detail and event.kind not in PRIVATE


def is_boundary(event):
    return (event.at is not None and (event.kind in {"close", "auto_night"}
                                     or event.kind == "phase" and event.reason != "prepare"))


def public_rows(log, gid):
    final_roles = {p.name.casefold(): p.role for p in log.picture_players}
    boundaries = [event.index for event in log.events if is_public(event) and is_boundary(event)]
    pointer = 0
    previous = None
    phase = ""
    turn = 0
    last_checks = {}
    for event in log.events:
        if not is_public(event):
            if event.kind == "check":
                last_checks[event.actor.casefold()] = (event.at, event.target)
            continue
        if event.kind == "turn":
            turn = max(turn, event.value or 0)
        if event.kind == "phase":
            phase = event.reason
        if event.kind == "auto_night":
            phase = "auto_night"
        if pointer < len(boundaries) and boundaries[pointer] == event.index:
            previous = event.index
            pointer += 1
        following = boundaries[pointer] if pointer < len(boundaries) else None
        actor = event.actor.casefold()
        check_at, check_target = last_checks.get(actor, (None, ""))
        age = event.at - check_at if event.at is not None and check_at is not None else None
        if age is None or not 0 <= age <= 60:
            check_target, age = "", None
        yield (gid, event.index, event.kind, event.at, event.clock, turn, phase,
               event.actor, event.target, event.role, event.reason, event.text,
               final_roles.get(actor, ""), previous, following, check_target, age)


_zip = None


def init_worker(archive):
    global _zip
    _zip = zipfile.ZipFile(archive)


def index_batch(batch):
    games, events, errors = [], [], []
    for gid, digest, day, *_ in batch:
        try:
            raw = gzip.decompress(_zip.read(html_name(gid)))
            if sha256(raw).hexdigest() != digest:
                raise ValueError("HTML SHA-256 mismatch")
            log = LogPageParser.parse(raw)
            if log.game_id != str(gid) or not log.complete or not log.is_over:
                raise ValueError("unexpected game ID, incomplete or unfinished log")
            rows = list(public_rows(log, gid))
            counts = Counter(row[2] for row in rows)
            hidden = sum(event.night_detail for event in log.events)
            private = sum(event.kind == "private_chat" and not event.night_detail for event in log.events)
            if len(rows) + hidden + private != len(log.events):
                raise ValueError("public/hidden/private row counts don't sum to log")
            starts = [event.index for event in log.events if event.kind == "start"]
            games.append((gid, digest, day, log.street_code or "", int(log.constructor), len(log.players),
                          len(log.events), len(rows), counts["chat"], counts["whisper"], hidden,
                          private, starts[0] if starts else None, json.dumps(Counter(reason for _, reason in log.diagnostics))))
            events.extend(rows)
        except Exception as exc:
            errors.append((gid, f"{type(exc).__name__}: {exc}"))
    return games, events, errors


def open_index(path, metadata):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.executescript(SCHEMA)
    old = dict(db.execute("SELECT key,value FROM metadata"))
    if old and old != metadata:
        db.close()
        raise ValueError(f"Index {path} belongs to different inputs; use another path")
    with db:
        db.executemany("INSERT OR IGNORE INTO metadata VALUES (?,?)", metadata.items())
    return db


def index(split_path, run, jobs):
    started = time.monotonic()
    split = json.loads(split_path.read_text(encoding="utf-8"))
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as manifest:
        rows = manifest_rows(manifest)
    if (dataset_hash(rows), file_hash(ARCHIVE), file_hash(PARSER)) != (
            split["dataset_sha256"], split["archive_sha256"], split["parser_sha256"]):
        raise ValueError("Frozen snapshot changed")
    closed = {game["game_id"] for part in ("control", "rare", "reserve") for game in split["partitions"][part]}
    metadata = {"dataset_sha256": split["dataset_sha256"], "archive_sha256": split["archive_sha256"],
                "parser_sha256": split["parser_sha256"], "split_sha256": file_hash(split_path),
                "index_script_sha256": file_hash(Path(__file__))}
    report = {}
    for name, selected in (("public-work", [row for row in rows if row[0] not in closed]),
                           ("public-sealed", [row for row in rows if row[0] in closed])):
        with closing(open_index(run / (name + ".sqlite3"), {**metadata, "partition": name})) as db:
            done = {row[0] for row in db.execute("SELECT id FROM games")}
            pending = [row for row in selected if row[0] not in done]
            print(f"{name}: {len(done)} complete, {len(pending)} to process", flush=True)
            batches = [pending[offset:offset+100] for offset in range(0, len(pending), 100)]
            with ProcessPoolExecutor(max_workers=jobs, initializer=init_worker, initargs=(ARCHIVE,)) as pool:
                for offset in range(0, len(batches), 2 * jobs):
                    for games, events, errors in pool.map(index_batch, batches[offset:offset+2*jobs]):
                        with db:
                            db.executemany("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", games)
                            db.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", events)
                            db.executemany("DELETE FROM errors WHERE id=?", [(row[0],) for row in games])
                            db.executemany("INSERT OR REPLACE INTO errors VALUES (?,?)", errors)
                        before = len(done)
                        done.update(row[0] for row in games)
                        if before//5000 != len(done)//5000 or errors:
                            print(f"{name}: {len(done)}/{len(selected)} in {time.monotonic()-started:.0f}s; errors in batch {len(errors)}", flush=True)
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            totals = db.execute("""SELECT count(*),sum(total_rows),sum(public_rows),sum(chats),sum(whispers),
                                    sum(hidden_rows),sum(private_rows),sum(start_index IS NULL) FROM games""").fetchone()
            errors = list(db.execute("SELECT id,error FROM errors ORDER BY id"))
            actual = {row[0] for row in db.execute("SELECT id FROM games")}
            expected = {row[0] for row in selected}
            integrity = db.execute("PRAGMA quick_check").fetchone()[0]
            report[name] = dict(zip(("games", "total_rows", "public_rows", "chats", "whispers",
                                    "hidden_rows", "private_rows", "games_without_public_roster"), totals))
            report[name].update({"errors": errors, "missing_ids": sorted(expected-actual),
                                 "extra_ids": sorted(actual-expected), "integrity": integrity})
    report.update(metadata, elapsed_seconds=round(time.monotonic()-started, 2))
    write_json(run / "public-index-report.json", report)
    print(json.dumps(report, ensure_ascii=False))
    if any(report[name]["errors"] or report[name]["missing_ids"] or report[name]["extra_ids"]
           or report[name]["integrity"] != "ok" for name in ("public-work", "public-sealed")):
        raise ValueError("Incomplete index; rerun to retry missing games")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--archive", type=Path, default=ARCHIVE)
    verify.add_argument("--compare-live", action="store_true")
    verify.add_argument("--out", type=Path, required=True)
    sample = sub.add_parser("reserve")
    sample.add_argument("--out", type=Path, default=RUN / "split.json")
    sample.add_argument("--seed", type=int, default=202612201833)
    sample.add_argument("--per-quarter", type=int, default=2)
    build = sub.add_parser("index")
    build.add_argument("--split", type=Path, default=RUN / "split.json")
    build.add_argument("--run", type=Path, default=RUN)
    build.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()
    RUN.mkdir(parents=True, exist_ok=True)
    if args.command == "verify":
        result = verify_archive(args.archive, args.compare_live)
        write_json(args.out, result)
        print(json.dumps(result, ensure_ascii=False))
    elif args.command == "reserve":
        reserve(args.out, args.seed, args.per_quarter)
    else:
        index(args.split, args.run, args.jobs)


if __name__ == "__main__":
    main()
