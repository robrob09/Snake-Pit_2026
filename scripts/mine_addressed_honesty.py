"""Find public addressed honesty wording in the local, verified log corpus.

The archive is used for discovery only. No private chat, night details, or final
roles are used to classify statements. Results are unlabelled examples.
"""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
import gzip
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import ADDRESS, _normal
from core.log_parser import LogPageParser

CORPUS = ROOT / "AppData/parser-corpus"
HONEST = re.compile(r"(?<!\w)(?:м+и+р+(?:н\w*|чик\w*|чек\w*|очек\w*|ок\w*|няк\w*|ы)?|ч+и+ж+(?:ик\w*|ок\w*|к\w*)?|честн\w*)(?!\w)", re.I)
ROW_BREAK = re.compile(r"<br\b[^>]*>", re.I)
RAW_ADDRESS = re.compile(r"to\s*\[|&#", re.I)
TAG = re.compile(r"<[^>]*>")
DISCOVERY = re.compile(
    r"мирчик|мирчек|мирочек|мирок|м{2,}ир|мой\s+мир|мир\s+тож|"
    r"чижик|чижок|чиж\s+тож|честн\w*\s+тож", re.I
)


def inspect_game(row):
    gid, digest = row
    raw = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"Archive hash mismatch: {gid}")
    # Numeric HTML entities can encode the relevant words or address.
    html = raw.decode("utf-8", errors="replace")
    if not any(RAW_ADDRESS.search(row) and DISCOVERY.search(unescape(TAG.sub("", row)))
               for row in ROW_BREAK.split(html)):
        return []
    log = LogPageParser.parse(raw)
    if log.game_id != str(gid):
        raise ValueError(f"Unexpected game id: {gid}")
    found = []
    for event in log.events:
        if event.kind != "chat" or event.night_detail:
            continue
        text = _normal(event.text)
        if not ADDRESS.search(text):
            continue
        words = HONEST.findall(ADDRESS.sub(" ", text))
        if words:
            found.append((tuple(words), [gid, event.index, event.actor, event.clock, event.text]))
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.out.exists():
        raise FileExistsError(args.out)
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id,sha256 FROM logs WHERE status='saved' ORDER BY id").fetchall()
    counts, examples = Counter(), defaultdict(list)
    with ProcessPoolExecutor(max_workers=args.jobs) as executor:
        for number, matches in enumerate(executor.map(inspect_game, rows, chunksize=40), 1):
            for words, example in matches:
                for word in set(words):
                    counts[word] += 1
                    if len(examples[word]) < 20:
                        examples[word].append(example)
            if number % 10000 == 0:
                print(f"Checked {number}/{len(rows)} games", flush=True)
    report = {"games": len(rows), "counts": counts, "examples": examples,
              "note": "All saved games were hash-checked. Games with discovery phrases were parsed; "
                      "counts cover addressed honesty words in those games. Examples are unlabelled "
                      "and retain the first 20 messages per word."}
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    print(f"Checked {len(rows)} games, {sum(counts.values())} word occurrences")


if __name__ == "__main__":
    main()
