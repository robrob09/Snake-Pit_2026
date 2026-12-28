"""Explore recurrent public wording behind missed development examples.

This is descriptive discovery, not a labelled estimate of detector quality.
Only public rows and preceding context are used. Examples are not fed back into
the running detector. Counts are messages, with games counted separately.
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
from core.critical_info import CriticalInfoDetector, RESULT, _plain
from core.log_parser import LogPageParser
from analyze_critical_corpus import score

CORPUS = ROOT / "AppData/parser-corpus"
ROLE = r"(?:ком(?:иссар\w*)?|серж\w*|врач\w*|док|шер(?:иф\w*)?)"
PATTERNS = {name: re.compile(value) for name, value in {
    "repeated_self_role": r"(?<!\w)я{2,4}\s+(?:не\s+)?" + ROLE + r"(?!\w)",
    "role_revealed_without_subject": r"\b" + ROLE + r"\s+(?:не\s+)?(?:вс|рас)крыл(?:ся|ась|ись)\b",
    "other_denied_role": r"\b(?:он|она|они)\s+(?:(?:же|точно|явно|вроде)\s+){0,2}не\s+" + ROLE + r"(?!\w)",
    "negative_bare_role_suffix": r"^не\s+" + ROLE + r"\s+(?:конечно|точно|вроде|наверное)[\s.!)]*$",
    "short_fake_dispute": r"^[\w-]{3,30}\s+лже[\s.!)]*$",
    "attack_own_citizen": r"\b(?:в|на)\s+(?:чиж\w*|пров\w*)\s+сво\w*\s+(?:ходит|пнул\w*|сажает|садит|бьет|ударил\w*)\b",
    "with_a_check": r"\bс\s+(?:провой|проверкой)\b",
    "reported_finding_freeze": r"\b(?:наш[её]л\w*|нашла|нашли|нашел)\s+(?:\w+\s+){0,2}мороз\w*\b|\b(?:меня|тебя|его|ее)\s+наш\w+\s+мороз\w*\b",
    "freeze_then_name": r"^мороз\s+[\w-]{3,30}(?:\s*[,!.]|\s*$)",
    "joke_retraction": r"^(?:ну\s+|лан\s+|ладно\s+)?я\s+пошутил\w*[\s.!)]*$",
}.items()}


def one(row):
    gid, expected = row
    raw = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"HTML SHA-256 mismatch: {gid}")
    log = LogPageParser.parse(raw)
    if log.game_id != str(gid) or not log.complete or not log.is_over:
        raise ValueError(f"Unexpected or incomplete game: {gid}")
    detector = CriticalInfoDetector(log.players)
    context, results = deque(maxlen=5), []
    last_chat = {}
    for event in log.events:
        if event.night_detail or event.kind == "private_chat":
            continue
        signals = detector.feed(event)
        if event.kind == "chat" and event.actor:
            plain, actor = _plain(event.text), event.actor.casefold()
            matched = [name for name, pattern in PATTERNS.items() if pattern.search(plain)]
            prior = last_chat.get(actor)
            if (prior and event.at is not None and prior[0] is not None and 0 <= event.at - prior[0] <= 20
                    and re.fullmatch(r"(?:моя\s+)?(?:прова|проверка)[\s.!)]*", plain)
                    and RESULT.search(prior[2])):
                matched.append("result_followed_by_check_word")
            last_chat[actor] = (event.at, event.index, plain)
            for name in matched:
                results.append((name, {"game_id": gid, "index": event.index, "clock": event.clock,
                                       "actor": event.actor, "text": event.text, "context": list(context),
                                       "signals": [{"kind": s.kind, "level": s.level} for s in signals],
                                       "preceding_same_speaker": prior[1:] if prior else None}))
        if event.kind in ("chat", "whisper", "phase", "close", "auto_night", "death", "jail"):
            context.append([event.clock, event.kind, event.actor, event.text])
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", type=int, default=5000)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--seed", type=int, default=20270509)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.games < 1 or args.jobs < 1:
        parser.error("--games and --jobs must be positive")
    if args.out.exists():
        raise FileExistsError(args.out)
    detector, parser_file = ROOT / "source/core/critical_info.py", ROOT / "source/core/log_parser.py"
    detector_hash, parser_hash = sha256(detector.read_bytes()).hexdigest(), sha256(parser_file.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id,sha256 FROM logs WHERE status='saved' ORDER BY id").fetchall()
    rows.sort(key=lambda row: score(row[0], 0, args.seed))
    rows = rows[:args.games]
    digest, counts, games, examples = sha256(), Counter(), defaultdict(set), defaultdict(list)
    for gid, checksum in rows:
        digest.update(f"{gid}\t{checksum}\n".encode())
    with ProcessPoolExecutor(max_workers=args.jobs) as executor:
        for number, result in enumerate(executor.map(one, rows, chunksize=40), 1):
            for name, example in result:
                counts[name] += 1
                if example["signals"]:
                    counts[name + "/any_candidate"] += 1
                games[name].add(example["game_id"])
                if len(examples[name]) < 30:
                    examples[name].append(example)
            if number % 1000 == 0:
                print(f"Mined {number}/{len(rows)} games", flush=True)
    if sha256(detector.read_bytes()).hexdigest() != detector_hash or sha256(parser_file.read_bytes()).hexdigest() != parser_hash:
        raise RuntimeError("Parser or detector changed during mining")
    report = {"games": len(rows), "sample_sha256": digest.hexdigest(), "seed": args.seed,
              "detector_sha256": detector_hash, "parser_sha256": parser_hash,
              "message_counts": counts, "game_counts": {k: len(v) for k, v in games.items()},
              "examples": examples,
              "note": "Unlabelled public message frequencies; any candidate can be semantically unrelated. Not precision or recall."}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    print(f"Mined {len(rows)} games; {sum(counts[k] for k in games)} matching messages")


if __name__ == "__main__":
    main()
