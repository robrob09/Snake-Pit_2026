"""Investigate unflagged 'abbreviated player name + result' phrases.

This is an offline discovery aid. A nickname prefix is only a hypothesis; the
script does not assign the suggested person as the object of a check.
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
from core.critical_info import AMBIGUOUS_NAME_WORDS, RESULT, CriticalInfoDetector, _normal, _plain
from core.log_parser import LogPageParser
from analyze_critical_corpus import score

CORPUS = ROOT / "AppData/parser-corpus"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--games", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=20261218)
    ap.add_argument("--report", type=Path, default=ROOT / "AppData/critical-info/abbreviated-nicknames.json")
    args = ap.parse_args()
    detector_path = ROOT / "source/core/critical_info.py"
    parser_path = ROOT / "source/core/log_parser.py"
    detector_digest = sha256(detector_path.read_bytes()).hexdigest()
    parser_digest = sha256(parser_path.read_bytes()).hexdigest()
    with closing(sqlite3.connect(f"file:{(CORPUS / 'manifest.sqlite3').as_posix()}?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id, sha256 FROM logs WHERE status='saved' ORDER BY id").fetchall()
    chosen = random.Random(args.seed).sample(rows, min(args.games, len(rows)))
    counts = Counter()
    samples = []
    input_hash = sha256()
    for num, (gid, expected) in enumerate(chosen, 1):
        input_hash.update(f"{gid} {expected}\n".encode())
        raw = gzip.decompress((CORPUS / 'html' / str(gid // 1000) / f'{gid}.html.gz').read_bytes())
        if sha256(raw).hexdigest() != expected:
            raise ValueError(f"HTML SHA-256 mismatch: {gid}")
        log = LogPageParser.parse(raw)
        if log.game_id != str(gid):
            raise ValueError(f"game ID mismatch: {gid}")
        detector = CriticalInfoDetector(log.players)
        context = deque(maxlen=5)
        for event in log.events:
            found = detector.feed(event)
            if event.kind == 'chat':
                text = _plain(event.text).strip(' ,.!:;—–-')
                match = re.fullmatch(r'([\w-]{4,})\s+([^\s]+)', text)
                if match and RESULT.fullmatch(match.group(2)) and match.group(1) not in AMBIGUOUS_NAME_WORDS:
                    alias = match.group(1)
                    names = [name for name in log.players if _normal(name).startswith(alias)
                             and len(_normal(name)) >= len(alias) + 2 and name.casefold() != event.actor.casefold()]
                    if len(names) == 1:
                        counts['all_unique_prefix_hypotheses'] += 1
                        if not found:
                            counts['unflagged'] += 1
                            rank = score(gid, event.index, args.seed)
                            samples.append({'rank': rank, 'game_id': gid, 'index': event.index, 'actor': event.actor,
                                            'text': event.text, 'possible_name': names[0], 'context': list(context)})
                        else:
                            counts['any_signal'] += 1
            if event.kind in ('chat', 'phase', 'close', 'auto_night', 'whisper', 'death'):
                context.append([event.clock, event.kind, event.actor, event.text])
        if num % 1000 == 0:
            print(f'Examined {num}/{len(chosen)} games', flush=True)
    if sha256(detector_path.read_bytes()).hexdigest() != detector_digest or sha256(parser_path.read_bytes()).hexdigest() != parser_digest:
        raise RuntimeError("Parser or detector changed during mining")
    report = {'games': len(chosen), 'seed': args.seed, 'game_digest': input_hash.hexdigest(),
              'detector_sha256': detector_digest, 'parser_sha256': parser_digest,
              'counts': dict(counts), 'samples': sorted(samples, key=lambda x: x['rank'])[:100],
              'note': 'Prefix matches are only candidates, not verified references or checks.'}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.report.with_suffix(args.report.suffix + '.tmp')
    with tmp.open('x', encoding='utf-8') as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
    os.replace(tmp, args.report)
    print(json.dumps(report['counts'], ensure_ascii=False))


if __name__ == '__main__':
    main()
