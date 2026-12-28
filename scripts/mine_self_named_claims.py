"""Find self-role statements written with the author's exact nickname.

This is a discovery sample. It uses public input only and does not infer a
player's real role. Common-word nicknames remain ambiguous even when exact.
"""

import argparse
from collections import Counter, deque
from contextlib import closing
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import re
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import CriticalInfoDetector, ROLES, _normal, _plain
from core.log_parser import LogPageParser
from analyze_critical_corpus import score

CORPUS = ROOT / "AppData/parser-corpus"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--games", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=20261221)
    ap.add_argument("--report", type=Path, default=ROOT / "AppData/critical-info/self-named-claims.json")
    args = ap.parse_args()
    detector_path, parser_path = ROOT / "source/core/critical_info.py", ROOT / "source/core/log_parser.py"
    detector_hash, parser_hash = sha256(detector_path.read_bytes()).hexdigest(), sha256(parser_path.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id,sha256 FROM logs WHERE status='saved' ORDER BY id").fetchall()
    selected = random.Random(args.seed).sample(rows, min(args.games, len(rows)))
    digest, counts, samples = sha256(), Counter(), []
    for number, (gid, expected) in enumerate(selected, 1):
        digest.update(f"{gid} {expected}\n".encode())
        raw = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
        if sha256(raw).hexdigest() != expected:
            raise ValueError(f"HTML SHA-256 mismatch: {gid}")
        log = LogPageParser.parse(raw)
        if log.game_id != str(gid):
            raise ValueError(f"game ID mismatch: {gid}")
        detector, context = CriticalInfoDetector(log.players), deque(maxlen=5)
        for event in log.events:
            found = detector.feed(event)
            if event.kind == "chat" and event.actor and detector.phase != "prepare":
                text, name = _plain(event.text).strip(" ,.!:;—–-"), _normal(event.actor)
                if len(name) >= 3:
                    for role, pattern in ROLES.items():
                        name_first = re.fullmatch(re.escape(name) + r"\s+(?:не\s+)?(?:" + pattern.pattern + r")", text)
                        role_first = re.fullmatch(r"(?:не\s+)?(?:" + pattern.pattern + r")\s+" + re.escape(name), text)
                        if not (name_first or role_first):
                            continue
                        counts["matches"] += 1
                        if not any(s.kind in {"role_claim", "role_denial"} and s.role == role for s in found):
                            counts["without_self_claim"] += 1
                            samples.append({"rank": score(gid, event.index, args.seed), "game_id": gid,
                                            "index": event.index, "actor": event.actor, "text": event.text,
                                            "role": role, "other_signals": [s.kind for s in found], "context": list(context)})
            if event.kind in ("chat", "phase", "close", "auto_night", "whisper", "death"):
                context.append([event.clock, event.kind, event.actor, event.text])
        if number % 1000 == 0:
            print(f"Examined {number}/{len(selected)} games", flush=True)
    if sha256(detector_path.read_bytes()).hexdigest() != detector_hash or sha256(parser_path.read_bytes()).hexdigest() != parser_hash:
        raise RuntimeError("Parser or detector changed during mining")
    report = {"games": len(selected), "seed": args.seed, "game_digest": digest.hexdigest(),
              "detector_sha256": detector_hash, "parser_sha256": parser_hash, "counts": dict(counts),
              "samples": sorted(samples, key=lambda x: x["rank"])[:100],
              "note": "An exact name may still be an ordinary word, quotation or joke."}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.report.with_suffix(args.report.suffix + ".tmp")
    with tmp.open("x", encoding="utf-8") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
    os.replace(tmp, args.report)
    print(json.dumps(report["counts"], ensure_ascii=False))


if __name__ == "__main__":
    main()
