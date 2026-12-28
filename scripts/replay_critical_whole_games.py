"""Replay reviewed public timelines through the local detector, without the index.

Each HTML digest and exported public timeline is checked against the manifest.
Use --replay-development only when the reviewed games were used to change rules.
"""

import argparse
from contextlib import closing
from dataclasses import asdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import CriticalInfoDetector
from core.log_parser import LogPageParser
from evaluate_critical_whole_games import evaluate
from sample_critical_whole_games import CORPUS, public_timeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--replay-development", action="store_true")
    parser.add_argument("--allow-corpus-extension", action="store_true", help="allow a changed corpus only when the reviewed games retain their sampled hashes")
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError(args.out)
    sample = json.loads(args.review.read_text(encoding="utf-8"))
    detector_file, parser_file = ROOT / "source/core/critical_info.py", ROOT / "source/core/log_parser.py"
    detector_hash, parser_hash = sha256(detector_file.read_bytes()).hexdigest(), sha256(parser_file.read_bytes()).hexdigest()
    if parser_hash != sample["parser_sha256"]:
        raise ValueError("The review was drawn with a different parser")
    if detector_hash != sample["detector_sha256"] and not args.replay_development:
        raise ValueError("The review was drawn with a different detector; use --replay-development only for development data")
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as manifest:
        rows = manifest.execute("SELECT id,sha256,day FROM logs WHERE status='saved' ORDER BY id").fetchall()
    digest, games = sha256(), {}
    for gid, checksum, day in rows:
        digest.update(f"{gid}\t{checksum}\t{day}\n".encode())
        games[gid] = (checksum, day)
    if digest.hexdigest() != sample["dataset_sha256"] and not args.allow_corpus_extension:
        raise ValueError("The corpus snapshot no longer matches the review")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE metadata(key TEXT,value TEXT)")
        db.executemany("INSERT INTO metadata VALUES (?,?)", [("dataset_sha256", digest.hexdigest()),
                       ("detector_sha256", detector_hash), ("parser_sha256", parser_hash)])
        db.execute("CREATE TABLE games(id INTEGER,sha256 TEXT,day TEXT)")
        db.execute("""CREATE TABLE signals(game_id INTEGER,source_index INTEGER,detected_index INTEGER,
                   kind TEXT,level TEXT,role TEXT,targets_json TEXT,target_basis TEXT,result_cues_json TEXT)""")
        for game in sample["games"]:
            gid = game["game_id"]
            expected, day = games[gid]
            db.execute("INSERT INTO games VALUES (?,?,?)", (gid, expected, day))
            raw = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
            if sha256(raw).hexdigest() != expected:
                raise ValueError(f"HTML SHA-256 mismatch: {gid}")
            log = LogPageParser.parse(raw)
            if log.game_id != str(gid) or game["day"] != day or public_timeline(log) != game["events"]:
                raise ValueError(f"Public timeline does not match the reviewed game {gid}")
            detector = CriticalInfoDetector(log.players)
            for event in log.events:
                for signal in detector.feed(event):
                    db.execute("INSERT INTO signals VALUES (?,?,?,?,?,?,?,?,?)",
                               (gid, signal.event_index, signal.detected_index, signal.kind, signal.level,
                                signal.role, json.dumps(signal.targets, ensure_ascii=False), signal.target_basis,
                                json.dumps([asdict(cue) for cue in signal.result_cues], ensure_ascii=False)))
        result = evaluate(sample, db, replay_development=args.replay_development, allow_corpus_extension=args.allow_corpus_extension)
    if sha256(detector_file.read_bytes()).hexdigest() != detector_hash or sha256(parser_file.read_bytes()).hexdigest() != parser_hash:
        raise RuntimeError("Parser or detector changed during replay")
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
    print(json.dumps(result["counts"], ensure_ascii=False))


if __name__ == "__main__":
    main()
