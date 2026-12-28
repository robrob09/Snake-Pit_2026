"""Study one-edit result spellings in public, context-limited messages.

This discovery aid does not establish that a message is a check. It uses no
final roles or hidden game actions, and only records preceding public context.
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
from core.critical_info import ADDRESS, RESULT, CriticalInfoDetector, _one_edit as one_edit, _plain
from core.log_parser import LogPageParser
from analyze_critical_corpus import score

CORPUS = ROOT / "AppData/parser-corpus"
BASE_WORDS = ("чиж", "маф", "мир", "босс", "маньяк", "всб", "вдб", "дочь", "пистолет")

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--games", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=20261220)
    ap.add_argument("--selection", type=Path, help="reuse an explicit ordered list of (game ID, SHA-256) pairs")
    ap.add_argument("--report", type=Path, default=ROOT / "AppData/critical-info/typo-candidates.json")
    args = ap.parse_args()
    detector_path, parser_path = ROOT / "source/core/critical_info.py", ROOT / "source/core/log_parser.py"
    detector_hash, parser_hash = sha256(detector_path.read_bytes()).hexdigest(), sha256(parser_path.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id,sha256 FROM logs WHERE status='saved' ORDER BY id").fetchall()
    if args.selection:
        selected = json.loads(args.selection.read_text(encoding="utf-8"))["games"]
        chosen = [(int(gid), checksum) for gid, checksum in selected]
        saved = dict(rows)
        if len({gid for gid, _ in chosen}) != len(chosen) or any(saved.get(gid) != checksum for gid, checksum in chosen):
            raise ValueError("Selection contains duplicate, absent, or changed games")
    else:
        chosen = random.Random(args.seed).sample(rows, min(args.games, len(rows)))
    input_hash, counts, samples = sha256(), Counter(), []
    for number, (gid, expected) in enumerate(chosen, 1):
        input_hash.update(f"{gid} {expected}\n".encode())
        raw = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
        if sha256(raw).hexdigest() != expected:
            raise ValueError(f"HTML SHA-256 mismatch: {gid}")
        log = LogPageParser.parse(raw)
        if log.game_id != str(gid):
            raise ValueError(f"game ID mismatch: {gid}")
        detector, context = CriticalInfoDetector(log.players), deque(maxlen=5)
        for event in log.events:
            found = detector.feed(event)
            if event.kind == "chat" and not found and detector.phase != "prepare":
                text = _plain(event.text).strip(" ,.!:()—–-")
                addressed = bool(ADDRESS.search(event.text))
                recent = detector._near_result(event)
                police_claim = any(detector.claims.get((event.actor.casefold(), role), False)
                                   for role in ("commissioner", "sergeant"))
                if (recent or addressed and police_claim) and re.fullmatch(r"[a-zа-я]{3,10}", text) and not RESULT.fullmatch(text):
                    meanings = [word for word in BASE_WORDS if one_edit(text, word)]
                    if meanings:
                        counts[text] += 1
                        samples.append({"rank": score(gid, event.index, args.seed), "game_id": gid,
                                        "index": event.index, "actor": event.actor, "text": event.text,
                                        "possible_base_words": meanings, "near_boundary": recent,
                                        "speaker_claimed_police": police_claim, "context": list(context)})
            if event.kind in ("chat", "phase", "close", "auto_night", "whisper", "death"):
                context.append([event.clock, event.kind, event.actor, event.text])
        if number % 1000 == 0:
            print(f"Examined {number}/{len(chosen)} games", flush=True)
    if sha256(detector_path.read_bytes()).hexdigest() != detector_hash or sha256(parser_path.read_bytes()).hexdigest() != parser_hash:
        raise RuntimeError("Parser or detector changed during mining")
    report = {"games": len(chosen), "seed": args.seed, "selection": str(args.selection) if args.selection else None,
              "game_digest": input_hash.hexdigest(),
              "detector_sha256": detector_hash, "parser_sha256": parser_hash, "candidates": sum(counts.values()),
              "terms": counts.most_common(), "samples": sorted(samples, key=lambda x: x["rank"])[:150],
              "note": "One-edit spelling matches in limited context are hypotheses, not labelled checks."}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.report.with_suffix(args.report.suffix + ".tmp")
    with tmp.open("x", encoding="utf-8") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
    os.replace(tmp, args.report)
    print(f"Found {report['candidates']} unflagged messages matching one edit")


if __name__ == "__main__":
    main()
