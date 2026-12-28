import unittest
import json
from pathlib import Path
import sqlite3
import tempfile

from holdout import eligible, select, verify_intake_manifest, checked_access_ledger


def game(n, day='2027-01-04', **changes):
    return {'game_id': n, 'sha256': f'{n:064x}', 'day': day, 'street': 'ul4', 'constructor': True,
            'players': 15, 'state': 'unopened', 'completed': True} | changes


class HoldoutTests(unittest.TestCase):
    def test_prior_id_hash_dates_states_and_duplicates(self):
        entries = [game(1), game(2), game(3, '2026-12-20'), game(4, state='opened'), game(5, completed=False),
                   game(6), game(7, sha256=f'{6:064x}'), game(8), game(9), game(10)]
        exposure = {'strict_blocked_ids': [1], 'strict_blocked_html_sha256': [f'{2:064x}']}
        result, rejected = eligible({'schema': 1, 'ingest_before_any_analysis': True, 'games': entries}, exposure, '2026-12-20', [game(9), game(99, sha256=f'{10:064x}')])
        self.assertEqual([e['game_id'] for e in result], [8])
        self.assertEqual(sum(rejected.values()), 9)

    def test_refuses_unattested_or_duplicate_id(self):
        exposure = {'strict_blocked_ids': [], 'strict_blocked_html_sha256': []}
        for intake in ({'schema': 1, 'games': []}, {'schema': 1, 'ingest_before_any_analysis': True, 'games': [game(1), game(1)]}):
            with self.assertRaises(ValueError):
                eligible(intake, exposure, '2026-12-20', [])

    def test_deterministic_disjoint_selection_and_insufficient_data(self):
        games = [game(i, street='ul4' if i % 2 else 'ul5') for i in range(1, 21)]
        a = select(games, 7, 2, 1, 1)
        self.assertEqual(a, select(list(reversed(games)), 7, 2, 1, 1))
        groups, _ = a
        ids = [e['game_id'] for g in groups.values() for e in g]
        self.assertEqual(len(ids), len(set(ids)))
        with self.assertRaises(ValueError):
            select(games, 7, 2, 2, 1)

    def test_intake_must_match_saved_manifest(self):
        entry = game(1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'manifest.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE logs (id,sha256,day,street,constructor,players,status)')
                db.execute('INSERT INTO logs VALUES (?,?,?,?,?,?,?)', (1, entry['sha256'], entry['day'], 'ul4', 1, 15, 'saved'))
            db.close()
            verify_intake_manifest({'games': [entry]}, path)
            with self.assertRaises(ValueError):
                verify_intake_manifest({'games': [entry | {'street': 'ul5'}]}, path)

    def test_access_ledger_requires_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'access.json'
            path.write_text(json.dumps({'schema': 1, 'games': [game(1)]}), encoding='utf-8')
            with self.assertRaises(ValueError):
                checked_access_ledger(path)
            path.write_text(json.dumps({'schema': 1, 'complete_through_intake': True, 'games': [game(1)]}), encoding='utf-8')
            self.assertEqual(len(checked_access_ledger(path)), 1)


if __name__ == '__main__':
    unittest.main()
