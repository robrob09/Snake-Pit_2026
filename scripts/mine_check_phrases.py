"""Mine phrases addressed to a recently checked player, using archive-only proxies.

Final roles and hidden actions are used to select examples for research, not
as features for the live detector; selected phrases are not guaranteed checks.
"""
import argparse
import concurrent.futures
from contextlib import closing
import gzip
from hashlib import sha256
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'source'))
from core.critical_info import ADDRESS, _plain
from core.log_parser import LogPageParser
CORPUS = ROOT / 'AppData' / 'parser-corpus'


def one(gid):
    path = CORPUS / 'html' / str(gid // 1000) / f'{gid}.html.gz'
    log = LogPageParser.parse(gzip.decompress(path.read_bytes()))
    police = {p.name.casefold() for p in log.picture_players if p.role in {'commissioner', 'sergeant'}}
    latest = None
    counts = Counter()
    examples = defaultdict(list)
    total = 0
    for event in log.events:
        if event.kind == 'check':
            latest = event.at, event.target.casefold()
        elif event.kind == 'chat' and event.at is not None and latest and latest[0] is not None and 0 <= event.at - latest[0] <= 30 and event.actor.casefold() in police:
            recipients = [name.casefold() for name in ADDRESS.findall(event.text)]
            if latest[1] in recipients:
                text = re.sub(r'[^\w ]+', ' ', _plain(event.text)).strip()
                text = ' '.join(text.split())
                counts[text] += 1
                if len(examples[text]) < 3:
                    examples[text].append([gid, event.clock, event.actor, event.text])
                total += 1
    return counts, dict(examples), total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int, default=10000)
    parser.add_argument('--jobs', type=int, default=8)
    parser.add_argument('--report', type=Path, default=ROOT / 'AppData' / 'critical-info' / 'checked-target-phrases.json')
    args = parser.parse_args()
    if args.limit < 1 or args.jobs < 1:
        parser.error('--limit and --jobs must be positive')
    detector_path = ROOT / 'source/core/critical_info.py'
    parser_path = ROOT / 'source/core/log_parser.py'
    detector_digest = sha256(detector_path.read_bytes()).hexdigest()
    parser_digest = sha256(parser_path.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS / 'manifest.sqlite3').resolve().as_uri() + '?mode=ro', uri=True)) as db:
        rows = list(db.execute("SELECT id,sha256 FROM logs WHERE status='saved' ORDER BY ((id * 2654435761) % 2147483647) LIMIT ?", (args.limit,)))
    ids = [row[0] for row in rows]
    dataset_digest = sha256(''.join(f'{gid}\t{digest}\n' for gid, digest in sorted(rows)).encode('utf-8')).hexdigest()
    counts, examples, total = Counter(), defaultdict(list), 0
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for i, (part, sample, n) in enumerate(pool.map(one, ids, chunksize=25), 1):
            counts.update(part)
            total += n
            for text, rows in sample.items():
                examples[text].extend(rows[:max(0, 3-len(examples[text]))])
            if i % 2000 == 0:
                print(i, flush=True)
    if sha256(detector_path.read_bytes()).hexdigest() != detector_digest or sha256(parser_path.read_bytes()).hexdigest() != parser_digest:
        raise RuntimeError('Parser or detector changed during mining; output is not published')
    output = {'games': len(ids), 'messages': total, 'detector_sha256': detector_digest, 'parser_sha256': parser_digest,
              'dataset_sha256': dataset_digest, 'phrases': [[text, n, examples[text]] for text, n in counts.most_common()]}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf-8')
    print('done', total, flush=True)


if __name__ == '__main__':
    main()
