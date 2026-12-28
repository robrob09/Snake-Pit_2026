"""Read-only inspection of legacy sources; write a new, immutable research checkpoint.

Run once for a named checkpoint. No network, no detector replay, no HTML content
inspection. The old archive's byte hash is compared to the prior full verification.
"""
import argparse
from collections import Counter
from contextlib import closing
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

DESKTOP = Path(__file__).resolve().parents[2]
WORKSPACE = DESKTOP.parent
OLD = DESKTOP / 'AppData/critical-info'
GOAL = OLD / 'goal-20261220'
BACKEND = WORKSPACE / 'SnakePitBackend'
SITE = WORKSPACE / 'Snake-Pit-website_2026'
ARCHIVE = DESKTOP / 'parser-corpus.zip'
LOCAL = DESKTOP / 'AppData/parser-corpus'
DEFAULT = DESKTOP / 'AppData/semantic-analysis/bootstrap-20261223'
ID_RE = re.compile(rb'(?<![0-9])[0-9]{7}(?![0-9])')
TEXT_EXT = {'.py', '.md', '.json', '.jsonl', '.txt', '.log', '.csv', '.tsv', '.html', '.js', '.ts', '.ps1', '.toml', '.yaml', '.yml'}


def sha(path):
    with path.open('rb') as f:
        return __import__('hashlib').file_digest(f, 'sha256').hexdigest()


def rel(path):
    return path.relative_to(WORKSPACE).as_posix()


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def ro(path):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], encoding='utf-8', errors='replace').strip()


def walk(base):
    return (p for p in base.rglob('*') if p.is_file() and '__pycache__' not in p.parts)


def manifest(db):
    rows = db.execute("SELECT id,sha256,day,street,constructor,players,result,bytes FROM logs WHERE status='saved' ORDER BY id").fetchall()
    return rows, db.execute('SELECT day,status,error FROM days ORDER BY day').fetchall(), db.execute('SELECT * FROM logs ORDER BY id').fetchall()


def manifest_summary(out):
    digest = sha(ARCHIVE)
    previous = read(GOAL / 'archive-verification.json')
    with zipfile.ZipFile(ARCHIVE) as z, tempfile.TemporaryDirectory(dir=out) as temp:
        names = z.namelist()
        path = Path(temp) / 'manifest.sqlite3'
        path.write_bytes(z.read('parser-corpus/manifest.sqlite3'))
        with closing(ro(path)) as db:
            rows, days, logs = manifest(db)
            integrity = db.execute('PRAGMA integrity_check').fetchone()[0]
        expected = {f'parser-corpus/html/{gid//1000}/{gid}.html.gz' for gid, *_ in rows}
        actual = {name for name in names if name.startswith('parser-corpus/html/') and not name.endswith('/')}
    with closing(ro(LOCAL / 'manifest.sqlite3')) as db:
        live_rows, live_days, live_logs = manifest(db)
    local_ids = {int(p.name.split('.')[0]) for p in (LOCAL / 'html').glob('*/*.html.gz')}
    ds = sha256(''.join(f'{gid}\t{h}\t{day}\n' for gid, h, day, *_ in rows).encode()).hexdigest()
    assert rows and integrity == 'ok' and len(names) == len(set(names)) and expected == actual
    assert logs == live_logs and days == live_days and live_rows == rows and local_ids == {r[0] for r in rows}
    assert len({r[1] for r in rows}) == len(rows)
    # Fail rather than carry a stale prior full-verification claim onto a new archive.
    assert digest == previous['archive_sha256'] and ds == previous['dataset_sha256'] and len(rows) == previous['games']
    return rows, {'archive': rel(ARCHIVE), 'sha256': digest, 'dataset_sha256': ds, 'size_bytes': ARCHIVE.stat().st_size,
                  'games': len(rows), 'zip_entries': len(names), 'html_entries': len(actual), 'unique_html_hashes': len({r[1] for r in rows}),
                  'days': dict(Counter(d[1] for d in days)), 'day_range': [days[0][0], days[-1][0]],
                  'year_counts': dict(sorted(Counter(r[2][:4] for r in rows).items())), 'street_counts': dict(sorted(Counter(r[3] or '(empty)' for r in rows).items())),
                  'constructors': sum(bool(r[4]) for r in rows), 'large_games': sum((r[5] or 0) >= 15 for r in rows),
                  'manifest_integrity': integrity, 'local_manifest_equal': True, 'local_html_id_set_equal': True,
                  'full_html_validation': 'Prior full validation, re-anchored by exact ZIP SHA-256; local HTML file bytes not rehashed.',
                  'prior_verification': rel(GOAL / 'archive-verification.json')}


def scan_sources():
    # No credentials, archive HTML corpus, dependency caches or previous generated content outside these scopes.
    bases = [OLD, DESKTOP / 'docs', DESKTOP / 'scripts', DESKTOP / 'tests', DESKTOP / 'source',
             BACKEND / 'scripts', BACKEND / 'tests', BACKEND / 'snakepit_backend', BACKEND / '.cache/audit',
             SITE / 'tests', SITE / 'scripts', LOCAL / 'live', LOCAL / 'calc-extra']
    paths = {p for base in bases for p in walk(base)}
    paths.update(p for p in LOCAL.iterdir() if p.is_file())
    paths.update(p for p in (DESKTOP / 'AppData').glob('*.json') if p.name not in {'auth.json', 'settings.json', 'anti_afk_messages.json'})
    paths.update([WORKSPACE / 'GOAL-critical-info.txt', DESKTOP / 'README.md', BACKEND / 'README.md', SITE / 'README.md'])
    # The filenames of workspace screenshots and test snapshots also document exposure.
    paths.update(p for p in WORKSPACE.iterdir() if p.is_file() and p.suffix.lower() in {'.png', '.jpg', '.webp'})
    return sorted(paths)


def collect_exposure(rows):
    known = {r[0] for r in rows}
    ids, individual, hashes = set(known), set(), {r[1] for r in rows}
    source_counts, indexes, files = {}, {}, {}
    for path in scan_sources():
        hits = {int(x) for x in ID_RE.findall(path.name.encode())}
        if path.suffix.lower() in TEXT_EXT:
            raw = path.read_bytes()
            hits.update(int(x) for x in ID_RE.findall(raw))
            files[rel(path)] = {'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}
        if hits:
            individual.update(hits)
            source_counts[rel(path)] = {'all_numeric_ids': len(hits), 'in_archive': len(hits & known)}
    paths = sorted(OLD.rglob('*.sqlite3')) + [BACKEND / 'snakepit.sqlite3', BACKEND / '.cache/rechecked-timeouts.sqlite3']
    for path in paths:
        found, found_hashes = set(), set()
        with closing(ro(path)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'games' in tables:
                cols = {r[1] for r in db.execute('PRAGMA table_info(games)')}
                id_col = 'id' if 'id' in cols else 'game_id'
                sql = f'SELECT {id_col},sha256 FROM games' if 'sha256' in cols else f'SELECT {id_col},NULL FROM games'
                for gid, digest in db.execute(sql):
                    found.add(int(gid))
                    if digest:
                        found_hashes.add(digest)
                if 'pilot' in path.name or 'smoke' in path.name or path.name == 'public-sealed.sqlite3':
                    individual.update(found)
            for table in sorted(tables & {'party_snapshots', 'turn_timeouts', 'player_timeouts', 'timeout_finished_parties'}):
                found.update(int(r[0]) for r in db.execute(f'SELECT DISTINCT party_id FROM {table}') if str(r[0]).isdigit())
        ids.update(found); hashes.update(found_hashes)
        indexes[rel(path)] = {'games': len(found), 'in_archive': len(found & known), 'hashes': len(found_hashes), 'bytes': path.stat().st_size}
    previous = read(GOAL / 'split.json')
    groups = {name: {r['game_id'] for r in group} for name, group in previous['partitions'].items()}
    individual.update(previous['previous_ids'])
    for group in groups.values():
        individual.update(group)
    ids.update(individual)
    return {'strict_blocked_ids': sorted(ids), 'strict_blocked_html_sha256': sorted(hashes),
            'documented_or_reserved_ids': sorted(individual), 'documented_or_reserved_in_archive': len(individual & known),
            'old_partitions': {n: sorted(g) for n, g in groups.items()}, 'old_prior_count': len(previous['previous_ids']),
            'sources': source_counts, 'sqlite_indexes': indexes,
            'notes': 'Numeric scans are deliberately overinclusive (including coincident seven-digit numbers). Not a count of manually reviewed games. All historical corpus games blocked from strict holdout, even automatic-only. Old reserve is not reopened.'}, files


def code_paths():
    paths = set()
    for base in [DESKTOP / 'source', DESKTOP / 'scripts', DESKTOP / 'tests', DESKTOP / 'docs',
                 BACKEND / 'snakepit_backend', BACKEND / 'scripts', BACKEND / 'tests']:
        paths.update(p for p in walk(base) if p.suffix.lower() in TEXT_EXT)
    paths.update([WORKSPACE / 'GOAL-critical-info.txt', DESKTOP / 'main.py', DESKTOP / 'README.md', DESKTOP / 'requirements.txt', DESKTOP / 'pyproject.toml', BACKEND / 'README.md', BACKEND / 'pyproject.toml', BACKEND / 'uv.lock'])
    return sorted(paths)


def build(out):
    out.mkdir(parents=True, exist_ok=False)
    rows, summary = manifest_summary(out)
    print('Archive verified by byte identity:', summary['games'], flush=True)
    exposure, files = collect_exposure(rows)
    print('Documented/reserved IDs within archive:', exposure['documented_or_reserved_in_archive'], flush=True)
    with gzip.open(out / 'exposure.json.gz', 'wt', encoding='utf-8') as f:
        json.dump(exposure, f, ensure_ascii=False, separators=(',', ':'))
    snapshot = out / 'baseline-code.zip'
    code = {}
    with zipfile.ZipFile(snapshot, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        for path in code_paths():
            raw = path.read_bytes(); code[rel(path)] = sha256(raw).hexdigest(); z.writestr(rel(path), raw)
    frozen = read(GOAL / 'algorithm-freeze.json')['files']
    checked = {p: sha(DESKTOP / p) == h for p, h in frozen.items()}
    if not all(checked.values()):
        raise ValueError(f'Legacy freeze differs: {checked}')
    report = {'checkpoint': 'bootstrap-20261223', 'archive': summary,
              'repos': {r.name: {'head': git(r, 'rev-parse', 'HEAD'), 'status': git(r, 'status', '--short', '--untracked-files=normal')} for r in [DESKTOP, BACKEND, SITE]},
              'legacy_freeze_matches': checked, 'source_files': code, 'legacy_text_inventory': files,
              'snapshot_sha256': sha(snapshot), 'exposure_sha256': sha(out / 'exposure.json.gz'),
              'exposure_summary': {'documented_or_reserved_in_archive': exposure['documented_or_reserved_in_archive'], 'strict_blocked_ids': len(exposure['strict_blocked_ids']), 'strict_blocked_hashes': len(exposure['strict_blocked_html_sha256']), 'sqlite_indexes': exposure['sqlite_indexes'], 'old_partitions': {k: len(v) for k,v in exposure['old_partitions'].items()}},
              'python': sys.version}
    dump(out / 'baseline.json', report)
    print('Snapshot and exposure ledger saved.', flush=True)


def verify(out):
    report = read(out / 'baseline.json')
    assert sha(ARCHIVE) == report['archive']['sha256']
    assert sha(out / 'baseline-code.zip') == report['snapshot_sha256']
    assert sha(out / 'exposure.json.gz') == report['exposure_sha256']
    with zipfile.ZipFile(out / 'baseline-code.zip') as z:
        assert z.testzip() is None and set(z.namelist()) == set(report['source_files'])
        assert all(sha256(z.read(p)).hexdigest() == h for p,h in report['source_files'].items())
    for p,h in report['source_files'].items():
        assert sha(WORKSPACE / p) == h, f'Legacy code changed: {p}'
    for p,meta in report['legacy_text_inventory'].items():
        assert sha(WORKSPACE / p) == meta['sha256'], f'Legacy text changed: {p}'
    with gzip.open(out / 'exposure.json.gz', 'rt', encoding='utf-8') as f:
        exposure = json.load(f)
    assert len(set(exposure['strict_blocked_html_sha256'])) >= report['archive']['games']
    assert len(set(exposure['strict_blocked_ids'])) >= report['archive']['games']
    print(f"Verified code snapshot ({len(report['source_files'])} files), legacy text ({len(report['legacy_text_inventory'])} files), ZIP and exposure ledger.")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    (verify if args.verify else build)(args.out.resolve())
