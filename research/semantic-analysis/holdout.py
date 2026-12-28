"""Metadata-only prospective reservation. No log/label/prediction reads.

The operator must quarantine new logs at ingestion and accurately maintain
the intake states. A reservation is a logical seal, not a cryptographic ACL.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re

from bootstrap import DEFAULT, read, ro, sha


HEX = re.compile(r'[0-9a-f]{64}\Z')
PROSPECTIVE_CUTOFF = '2026-12-23'  # Bootstrap day, not merely last archive day.


def load_exposure(checkpoint):
    report = read(checkpoint / 'baseline.json')
    path = checkpoint / 'exposure.json.gz'
    if sha(path) != report['exposure_sha256']:
        raise ValueError('Exposure ledger SHA mismatch')
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        return report, json.load(f)


def eligible(intake, exposure, cutoff, previous):
    if intake.get('schema') != 1 or intake.get('ingest_before_any_analysis') is not True:
        raise ValueError('Explicit pre-analysis quarantine provenance required')
    entries = intake['games']
    if any(not isinstance(e['game_id'], int) or e['game_id'] <= 0 or not HEX.fullmatch(e['sha256']) for e in entries):
        raise ValueError('Invalid game ID or HTML digest')
    if len({e['game_id'] for e in entries}) != len(entries):
        raise ValueError('Duplicate game ID in intake')
    used_ids = set(exposure['strict_blocked_ids']); used_hashes = set(exposure['strict_blocked_html_sha256'])
    for e in previous:
        used_ids.add(e['game_id']); used_hashes.add(e['sha256'])
    duplicates = Counter(e['sha256'] for e in entries)
    accepted, reasons = [], Counter()
    cutoff_date = date.fromisoformat(cutoff)
    for e in entries:
        day = date.fromisoformat(e['day'])
        if e['game_id'] in used_ids or e['sha256'] in used_hashes:
            reasons['previously_exposed_or_reserved'] += 1
        elif day <= cutoff_date:
            reasons['historical_period'] += 1
        elif duplicates[e['sha256']] != 1:
            reasons['duplicate_html'] += 1
        elif e['state'] != 'unopened' or e.get('completed') is not True:
            reasons['not_unopened_completed'] += 1
        else:
            accepted.append(e)
    return accepted, dict(reasons)


def rank(seed, group, e):
    return sha256(f"{seed}/{group}/{e['game_id']}/{e['sha256']}".encode()).digest()


def select(entries, seed, per_week, min_weeks, rare_per_group):
    if min(per_week, min_weeks, rare_per_group) <= 0:
        raise ValueError('Positive allocation sizes required')
    weeks = defaultdict(list)
    for e in entries:
        year, week, _ = date.fromisoformat(e['day']).isocalendar()
        weeks[f'{year}-W{week:02d}'].append(e)
    if len(weeks) < min_weeks:
        raise ValueError(f'Need {min_weeks} complete intake week strata; got {len(weeks)}')
    groups = {'control': [], 'reserve': [], 'rare': []}
    used = set()

    def take(name, members, n, stratum):
        pool = [e for e in members if e['game_id'] not in used]
        if len(pool) < n:
            raise ValueError(f'{name}/{stratum}: need {n}; have {len(pool)}')
        chosen = sorted(pool, key=lambda e: rank(seed, f'{name}/{stratum}', e))[:n]
        for e in chosen:
            groups[name].append({k: e[k] for k in ('game_id', 'sha256', 'day', 'street', 'constructor', 'players')} | {'stratum': stratum, 'pool_size': len(pool)})
            used.add(e['game_id'])

    for week, members in sorted(weeks.items()):
        take('control', members, per_week, week)
        take('reserve', members, per_week, week)
    for tag, predicate in (('ul4', lambda e: e['street'] == 'ul4'), ('ul5', lambda e: e['street'] == 'ul5'),
                           ('constructor', lambda e: bool(e['constructor'])), ('large', lambda e: e['players'] >= 15)):
        take('rare', [e for e in entries if predicate(e)], rare_per_group, tag)
    return groups, {k: len(v) for k,v in sorted(weeks.items())}


def previous_reservations(directory):
    prior = []
    for p in sorted(directory.glob('*.json')):
        doc = read(p)
        for group in doc['partitions'].values():
            prior.extend(group)
    return prior


def checked_access_ledger(path):
    doc = read(path)
    if doc.get('schema') != 1 or doc.get('complete_through_intake') is not True:
        raise ValueError('Complete prospective access ledger attestation required')
    games = doc['games']
    if any(not isinstance(e['game_id'], int) or e['game_id'] <= 0 or not HEX.fullmatch(e['sha256']) for e in games):
        raise ValueError('Invalid accessed game metadata')
    return games


def verify_intake_manifest(intake, path):
    """Check the operator-provided quarantine metadata against a frozen SQLite manifest."""
    wal = Path(str(path) + '-wal')
    if wal.exists() and wal.stat().st_size:
        raise ValueError('Manifest must be frozen/checkpointed before reservation')
    with closing(ro(path)) as db:
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Invalid intake manifest')
        rows = {r[0]: r[1:] for r in db.execute("SELECT id,sha256,day,street,constructor,players FROM logs WHERE status='saved'")}
    for e in intake['games']:
        actual = rows.get(e['game_id'])
        expected = (e['sha256'], e['day'], e['street'], int(e['constructor']), e['players'])
        if actual is None or actual != expected:
            raise ValueError('Intake game missing from saved manifest or metadata differs')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--checkpoint', type=Path, default=DEFAULT)
    p.add_argument('--intake', type=Path, required=True, help='Metadata and quarantine status only; see EVALUATION.md')
    p.add_argument('--manifest', type=Path, required=True, help='Frozen verified SQLite manifest of new intake')
    p.add_argument('--access-ledger', type=Path, required=True, help='All prospective games already seen by any analyst or work pipeline')
    p.add_argument('--directory', type=Path, required=True, help='Permanent reservation registry; keep every prior split here')
    p.add_argument('--name', default='prospective-v1')
    p.add_argument('--seed', type=int, default=20261223)
    p.add_argument('--per-week', type=int, default=50)
    p.add_argument('--min-weeks', type=int, default=4)
    p.add_argument('--rare-per-group', type=int, default=10)
    p.add_argument('--preview', action='store_true')
    args = p.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_-]+', args.name):
        p.error('Invalid reservation name')
    report, exposure = load_exposure(args.checkpoint)
    intake = read(args.intake)
    verify_intake_manifest(intake, args.manifest)
    accessed = checked_access_ledger(args.access_ledger)
    cutoff = max(PROSPECTIVE_CUTOFF, report['archive']['day_range'][1])
    entries, reasons = eligible(intake, exposure, cutoff, previous_reservations(args.directory) + accessed)
    print(json.dumps({'eligible': len(entries), 'excluded': reasons}))
    if args.preview:
        return
    partitions, sizes = select(entries, args.seed, args.per_week, args.min_weeks, args.rare_per_group)
    doc = {'schema': 1, 'seed': args.seed, 'intake_sha256': sha(args.intake), 'exposure_sha256': report['exposure_sha256'],
           'manifest_sha256': sha(args.manifest), 'access_ledger_sha256': sha(args.access_ledger),
           'cutoff': cutoff, 'eligible_count': len(entries), 'excluded': reasons,
           'week_sizes': sizes, 'partitions': partitions, 'allocation': {'per_week': args.per_week, 'min_weeks': args.min_weeks, 'rare_per_group': args.rare_per_group}}
    args.directory.mkdir(parents=True, exist_ok=True)
    with (args.directory / (args.name + '.json')).open('x', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: len(v) for k,v in partitions.items()}))


if __name__ == '__main__':
    main()
