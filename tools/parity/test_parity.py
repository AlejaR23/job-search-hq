"""Exercise the actual scheduled runners with credential-free responses."""
from contextlib import closing, redirect_stdout
from datetime import datetime
import importlib.util
from io import StringIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('test_parity_runner', HERE / 'parity.py')
parity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parity)
STAMP = datetime(2026, 6, 2, 10, 30)


class ParityTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        profile = json.loads((parity.APP / 'examples' / 'profile-example-operations.json').read_text(encoding='utf-8'))
        profile['work_rules'].update(home_country='Uruguay', authorized_countries=[])
        profile['search'].update(judge_budget=0, workday_page_pause_seconds=0, companies=[
            dict(label='Example Works', provider='greenhouse', board='exampleworks', found_by='Fixture'),
            dict(label='Example Works', provider='workday', board='exampleworks',
                 host='exampleworks.wd1.myworkdayjobs.com', site='careers', found_by='Fixture'),
        ])
        (self.root / 'profile.json').write_text(json.dumps(profile), encoding='utf-8')
        options = {name: {'enabled': name in ('configured_boards', 'workday')}
                   for name in parity.load_daily().ai_shadow.engines.NAMES}
        (self.root / 'settings.json').write_text(json.dumps({'search_engines': options}), encoding='utf-8')
        work = self.root / 'work'
        work.mkdir()
        (work / 'daily-runs').mkdir()
        (work / 'daily-runs' / 'saved.json').write_text('{}', encoding='utf-8')
        (work / 'daily-runs.sqlite3').write_bytes(b'stale ledger')

    def http(self, method, url, body):
        if 'greenhouse' in url:
            result = {'jobs': [{'id': '81', 'title': 'Operations Analyst',
                                'absolute_url': 'https://exampleworks.invalid/jobs/81',
                                'first_published': '2026-06-01',
                                'location': {'name': 'Montevideo, UY'}, 'content': 'Process improvement'}]}
        elif method == 'POST' and 'myworkdayjobs.com' in url:
            self.assertIn('appliedFacets', json.loads(body))
            result = {'total': 0, 'jobPostings': []}
        else:
            self.fail(f'Unexpected fixture request: {method} {url}')
        return 200, {'Content-Type': 'application/json'}, json.dumps(result).encode('utf-8')

    def complete(self, prompt, schema):
        return {'queries': [], 'employers': [], 'filters': []}

    def test_round_trip_and_unrecorded_post_body(self):
        store = parity.load_daily().land_search.store
        tracker = self.root / 'work' / 'applications-tracker.sqlite3'
        with closing(store.Store(tracker)) as storage:
            storage.create()
        original = tracker.read_bytes()
        before, fixture = parity.exercise(self.root, STAMP, http=self.http, complete=self.complete)
        for runs in before.values():
            self.assertIn('Operations Analyst', [job['title'] for job in runs['results']])
            self.assertTrue(any(row['method'] == 'POST' and row['body'] for row in runs['requests']))
            self.assertTrue(runs['tracker_effects'])
        self.assertEqual(len(before['review']['ai_prompts']), 1)
        self.assertEqual(before['legacy']['ai_prompts'], [])
        self.assertEqual(parity.exercise(self.root, STAMP, fixtures=fixture)[0], before)
        self.assertEqual(tracker.read_bytes(), original)
        self.assertEqual((self.root / 'work' / 'daily-runs.sqlite3').read_bytes(), b'stale ledger')
        self.assertTrue((self.root / 'work' / 'daily-runs' / 'saved.json').exists())
        event = next(event for event in fixture['legacy'] if event['kind'] == 'http' and event['input']['method'] == 'POST')
        event['input']['body'] = '{}'
        with self.assertRaisesRegex(parity.MissingRecording, 'Unrecorded http'):
            parity.exercise(self.root, STAMP, fixtures=fixture)

    def test_tracker_diff(self):
        tracker = self.root / 'tracker.sqlite3'
        with closing(sqlite3.connect(tracker)) as db, db:
            db.execute('CREATE TABLE jobs (id INTEGER PRIMARY KEY, title TEXT)')
            db.execute("INSERT INTO jobs VALUES (1, 'Operations Analyst')")
        before = parity.table_rows(tracker)
        with closing(sqlite3.connect(tracker)) as db, db:
            db.execute("UPDATE jobs SET title='Senior Operations Analyst' WHERE id=1")
            db.execute("INSERT INTO jobs VALUES (2, 'Program Coordinator')")
        self.assertEqual([change['change'] for change in parity.tracker_diff(before, parity.table_rows(tracker))],
                         ['changed', 'added'])

    def test_compare_reports_differences_and_returns_one(self):
        before, after = (self.root / name for name in ('before.json', 'after.json'))
        before.write_text('{"results": []}', encoding='utf-8')
        after.write_text('{"results": ["Operations Analyst"]}', encoding='utf-8')
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(parity.main(['compare', str(before), str(after)]), 1)
        self.assertIn('+    "Operations Analyst"', output.getvalue())


if __name__ == '__main__':
    unittest.main()
