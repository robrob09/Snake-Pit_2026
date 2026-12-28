"""Inspect public examples of candidate idioms on a deterministic game sample.

Frequency is descriptive, not a measure of precision or recall. The output
contains no final roles, private chat or night actions.
"""

import argparse
from collections import Counter, defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import _plain
from core.log_parser import LogPageParser
from analyze_critical_corpus import score

CORPUS = ROOT / "AppData/parser-corpus"
PATTERNS = {
    "police_metaphor": r"\b(?:блюс(?:т|ть)ител\w*|страж\w*)\s+порядка\b",
    "police_colloquial": r"\b(?:камерс|комерас|коммерс)\b",
    "hedged_self_role": r"\bя\s+(?:вроде|опять|опать|снова|наверное|может|кажется)\s+(?:не\s+)?(?:ком\w*|врач\w*|док|серж\w*|шер\w*|мороз\w*)\b",
    "self_freeze_end": r"\bя\s+(?:уже\s+)?больше\s+не\s+(?:в\s+)?мороз(?:е|а|у)?\b",
    "past_self_freeze": r"\bя\s+(?:в|под)\s+мороз(?:е|ом)\s+был(?:а|о)?\b",
    "hidden_disclosure": r"\b(?:вижу|видел\w*|видно)\s+скрыт(?:ую|ая)\b",
    "idiomatic_check_mention": r"\b(?:прова|проверка)\s+была\b.{0,80}\bесли\s+(?:что|че|чо)\b|\bесли\s+(?:что|че|чо)\b.{0,80}\b(?:прова|проверка)\s+была\b",
    "check_intent": r"\b(?:хочу|хочется|надо|нужно|пора|успею|попробую|собираюсь)\s+(?:(?:скорее|быстрее|же|уже|еще)\s+){0,3}пров(?:у|ы|ерку|ерки)\s+(?:дать|нажать|сделать)\b",
    "checked_typo": r"\b(?:ты|он|она)\s+(?:же\s+|тоже\s+)?провп\b",
    "freeze_typo": r"^(?:я\s+)?(?:не\s*)?(?:марос|мароз|морос)[\s.!()]*$",
    "bodyguard_short": r"^(?:я\s+тело|тело\s+я)[\s.!()]*$",
    "check_noun_typo": r"\b(?:проа|провва)\b",
}
PATTERNS = {name: re.compile(pattern) for name, pattern in PATTERNS.items()}


def one(row):
    gid, expected = row
    raw = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"HTML SHA-256 mismatch: {gid}")
    log = LogPageParser.parse(raw)
    if log.game_id != str(gid):
        raise ValueError(f"Unexpected game ID: {gid}")
    result, context = [], deque(maxlen=4)
    for event in log.events:
        if event.night_detail or event.kind == "private_chat":
            continue
        if event.kind == "chat":
            plain = _plain(event.text)
            for name, pattern in PATTERNS.items():
                if pattern.search(plain):
                    result.append((name, {"game_id": gid, "index": event.index, "clock": event.clock,
                                          "phase": event.phase, "actor": event.actor, "text": event.text,
                                          "context": list(context)}))
        if event.kind in ("chat", "whisper", "phase", "close", "auto_night"):
            context.append([event.clock, event.kind, event.actor, event.text])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", type=int, default=10000)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--seed", type=int, default=20270421)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.games < 1 or args.jobs < 1:
        parser.error("--games and --jobs must be positive")
    if args.out.exists():
        raise FileExistsError(args.out)
    detector = ROOT / "source/core/critical_info.py"
    parser_file = ROOT / "source/core/log_parser.py"
    detector_hash, parser_hash = sha256(detector.read_bytes()).hexdigest(), sha256(parser_file.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id,sha256 FROM logs WHERE status='saved' ORDER BY id").fetchall()
    rows.sort(key=lambda row: score(row[0], 0, args.seed))
    rows = rows[:args.games]
    digest, counts, examples = sha256(), Counter(), defaultdict(list)
    for gid, checksum in rows:
        digest.update(f"{gid}\t{checksum}\n".encode())
    with ProcessPoolExecutor(max_workers=args.jobs) as executor:
        for number, result in enumerate(executor.map(one, rows, chunksize=40), 1):
            for name, example in result:
                counts[name] += 1
                if len(examples[name]) < 30:
                    examples[name].append(example)
            if number % 2000 == 0:
                print(f"Mined {number}/{len(rows)} games", flush=True)
    if sha256(detector.read_bytes()).hexdigest() != detector_hash or sha256(parser_file.read_bytes()).hexdigest() != parser_hash:
        raise RuntimeError("Parser or detector changed during mining")
    result = {"games": len(rows), "sample_sha256": digest.hexdigest(), "seed": args.seed,
              "detector_sha256": detector_hash, "parser_sha256": parser_hash,
              "counts": counts, "examples": examples,
              "note": "Counts are unlabelled public messages, not estimated precision or recall."}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
    print(f"Mined {len(rows)} games; {sum(counts.values())} candidate occurrences")


if __name__ == "__main__":
    main()
