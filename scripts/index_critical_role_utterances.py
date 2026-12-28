"""Index all public utterances of final-roster police for offline discovery.

Final roster roles may have changed during a game and may not have been public
when a message was written. They are retrospective sampling proxies only: this
index must never be used as live detector input or as a truth label. A whisper
row is a public system announcement, not its hidden content.
"""

import argparse
import ast
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import ADDRESS, CHECK, RESULT, _plain
from core.log_parser import LogPageParser

CORPUS = ROOT / "AppData/parser-corpus"
OUTPUT = ROOT / "AppData/critical-info/police-public-utterances.sqlite3"
POLICE = {"commissioner", "sergeant"}
WORD = re.compile(r"[\w-]+", re.UNICODE)
FEATURE_SOURCE_NAMES = frozenset({"ADDRESS", "EMOTE", "EMOTE_ALIASES", "URL", "MIXED_WORD", "CONFUSABLES",
                                  "SPACED_WORDS", "CHECK", "RESULT", "_normal", "_plain"})
SCHEMA = """
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE games(id INTEGER PRIMARY KEY, day TEXT NOT NULL, sha256 TEXT NOT NULL,
                   final_police_players INTEGER NOT NULL, public_rows INTEGER NOT NULL);
CREATE TABLE utterances(game_id INTEGER NOT NULL, source_index INTEGER NOT NULL,
    kind TEXT NOT NULL, actor TEXT NOT NULL, final_role_proxy TEXT NOT NULL,
    phase TEXT NOT NULL, source_at INTEGER, clock TEXT, since_boundary INTEGER,
    until_next_boundary INTEGER, addresses_json TEXT NOT NULL, text TEXT NOT NULL,
    normalized_text TEXT NOT NULL, check_word INTEGER NOT NULL, result_word INTEGER NOT NULL,
    PRIMARY KEY(game_id,source_index), FOREIGN KEY(game_id) REFERENCES games(id));
CREATE TABLE vocabulary(phase TEXT NOT NULL, token TEXT NOT NULL, messages INTEGER NOT NULL,
                        PRIMARY KEY(phase,token));
"""


def feature_fingerprint_text(source):
    """Fingerprint exactly the normalizer and lexical expressions stored here."""
    definitions = {}
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in FEATURE_SOURCE_NAMES:
            definitions[node.name] = ast.dump(node, include_attributes=False)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in FEATURE_SOURCE_NAMES:
                    definitions[target.id] = ast.dump(node, include_attributes=False)
    missing = FEATURE_SOURCE_NAMES - definitions.keys()
    if missing:
        raise ValueError(f"Missing feature definitions: {sorted(missing)}")
    return sha256(json.dumps(definitions, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def feature_fingerprint(path):
    return feature_fingerprint_text(Path(path).read_text(encoding="utf-8"))


def boundary(event):
    return (not event.night_detail and event.at is not None
            and (event.kind in ("close", "auto_night")
                 or event.kind == "phase" and event.reason != "prepare"))


def extract_public_police(log, game_id):
    """Extract public rows only; role and next-boundary columns are offline."""
    police = {p.name.casefold(): p.role for p in log.picture_players if p.role in POLICE}
    next_boundary, upcoming = {}, None
    for event in reversed(log.events):
        next_boundary[event.index] = upcoming
        if boundary(event):
            upcoming = event.at
    rows, words, phase, last_boundary = [], Counter(), "", None
    for event in log.events:
        if event.night_detail:
            continue
        if event.kind == "phase":
            phase = event.reason
        if boundary(event):
            last_boundary = event.at
        if event.kind not in ("chat", "whisper") or not event.actor:
            continue
        role = police.get(event.actor.casefold())
        if not role:
            continue
        at = event.at
        after = at - last_boundary if at is not None and last_boundary is not None and at >= last_boundary else None
        before_at = next_boundary[event.index]
        before = before_at - at if at is not None and before_at is not None and before_at >= at else None
        is_chat = event.kind == "chat"
        normalized = _plain(event.text) if is_chat else ""
        addresses = ADDRESS.findall(event.text) if is_chat else [event.target] if event.target else []
        if is_chat:
            for word in set(WORD.findall(normalized)):
                words[(phase or "unknown", word)] += 1
        rows.append((game_id, event.index, event.kind, event.actor, role, phase or "unknown",
                     at, event.clock, after, before, json.dumps(addresses, ensure_ascii=False), event.text,
                     normalized, int(bool(is_chat and CHECK.search(normalized))),
                     int(bool(is_chat and RESULT.search(normalized)))))
    return len(police), rows, words


def process_batch(rows):
    games, utterances, words, counts, errors = [], [], Counter(), Counter(), []
    for gid, digest, day in rows:
        try:
            raw = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
            if sha256(raw).hexdigest() != digest:
                raise ValueError("HTML SHA-256 differs from manifest")
            log = LogPageParser.parse(raw)
            if log.game_id != str(gid) or not log.complete or not log.is_over:
                raise ValueError("Unexpected or incomplete game")
            count, found, vocabulary = extract_public_police(log, gid)
            games.append((gid, day, digest, count, len(found)))
            utterances.extend(found)
            words.update(vocabulary)
            counts["games"] += 1
            counts["games_with_final_police"] += bool(count)
            counts["final_police_players"] += count
            for row in found:
                counts["rows/" + row[2]] += 1
                counts["phase/" + row[5] + "/" + row[2]] += 1
                if row[2] == "chat":
                    counts["lexical/check_word"] += row[13]
                    counts["lexical/result_word"] += row[14]
        except Exception as exc:
            errors.append((gid, str(exc)))
    return games, utterances, words, counts, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--limit", type=int, help="smoke test only; full analysis omits this option")
    parser.add_argument("--out", type=Path, default=OUTPUT)
    args = parser.parse_args()
    if args.jobs < 1 or args.limit is not None and args.limit < 1:
        parser.error("--jobs and --limit must be positive")
    destination = args.out.resolve()
    part = destination.with_name(destination.name + ".part")
    if destination.exists() or part.exists():
        raise FileExistsError("Output or temporary output already exists")
    detector_file, parser_file = ROOT / "source/core/critical_info.py", ROOT / "source/core/log_parser.py"
    detector_hash = sha256(detector_file.read_bytes()).hexdigest()
    parser_hash = sha256(parser_file.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as manifest:
        statuses = dict(manifest.execute("SELECT status,count(*) FROM logs GROUP BY status"))
        rows = manifest.execute("SELECT id,sha256,day FROM logs WHERE status='saved' ORDER BY id").fetchall()
    if set(statuses) != {"saved"}:
        raise ValueError(f"Corpus has incomplete downloads: {statuses}")
    selection = rows[:args.limit] if args.limit else rows
    digest = sha256()
    for gid, checksum, day in selection:
        digest.update(f"{gid}\t{checksum}\t{day}\n".encode())
    sample_hash = digest.hexdigest()
    tasks = [selection[i:i+50] for i in range(0, len(selection), 50)]
    words, counts, errors = Counter(), Counter(), []
    started = time.monotonic()
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(part)) as db:
            db.executescript(SCHEMA)
            db.execute("PRAGMA journal_mode=OFF")
            db.execute("PRAGMA synchronous=OFF")
            with ProcessPoolExecutor(max_workers=args.jobs) as executor:
                for number, (games, utterances, vocabulary, stats, failures) in enumerate(executor.map(process_batch, tasks), 1):
                    errors.extend(failures)
                    if errors:
                        raise RuntimeError(f"Games could not be indexed: {errors[:5]}")
                    db.executemany("INSERT INTO games VALUES (?,?,?,?,?)", games)
                    db.executemany("INSERT INTO utterances VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", utterances)
                    words.update(vocabulary)
                    counts.update(stats)
                    if number % 20 == 0 or number == len(tasks):
                        print(f"Indexed {min(number * 50, len(selection))}/{len(selection)} games", flush=True)
            if counts["games"] != len(selection):
                raise RuntimeError("Not every selected game was indexed")
            if sha256(detector_file.read_bytes()).hexdigest() != detector_hash or sha256(parser_file.read_bytes()).hexdigest() != parser_hash:
                raise RuntimeError("Parser or normalization changed during indexing")
            with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as manifest:
                current = manifest.execute("SELECT id,sha256,day FROM logs WHERE status='saved' ORDER BY id").fetchall()
            if current != rows:
                raise RuntimeError("Corpus changed during indexing")
            db.executemany("INSERT INTO vocabulary VALUES (?,?,?)", ((phase, token, count) for (phase, token), count in words.items()))
            metadata = {"dataset_sha256": sample_hash, "parser_sha256": parser_hash, "detector_sha256": detector_hash,
                        "feature_sha256": feature_fingerprint(detector_file),
                        "selected": str(len(selection)), "complete_corpus": str(args.limit is None).lower(),
                        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
                        "note": "Final roster role and next boundary are retrospective offline proxies, never live inputs. Whisper contents are unknown. Lexical markers are not verified checks."}
            db.executemany("INSERT INTO metadata VALUES (?,?)", metadata.items())
            db.execute("CREATE INDEX utterances_actor_phase ON utterances(final_role_proxy,phase,kind)")
            db.execute("CREATE INDEX vocabulary_token ON vocabulary(token)")
            db.commit()
            if (db.execute("SELECT count(*) FROM games").fetchone()[0] != len(selection)
                    or db.execute("SELECT count(*) FROM utterances").fetchone()[0] != counts["rows/chat"] + counts["rows/whisper"]
                    or db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"):
                raise RuntimeError("Offline utterance index failed validation")
        os.replace(part, destination)
    except Exception:
        if part.exists():
            part.unlink()
        raise
    print(json.dumps({"selected": len(selection), "dataset_sha256": sample_hash,
                      "counts": counts, "distinct_phase_tokens": len(words),
                      "elapsed_seconds": round(time.monotonic() - started, 2)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
