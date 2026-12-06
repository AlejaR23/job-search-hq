"""Offline contracts for the shared daily clock, saved state, and provider seam."""
from contextlib import closing
from datetime import date, datetime, timezone
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('run_fixtures', HERE / 'test_daily_run.py')
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)


class BatchThree(fixtures.Base):
    def setUp(self):
        super().setUp()
        self.account_probe = self.enterContext(patch.object(self.dr.judge.seam, 'connected_accounts', return_value=set()))

    def profile_for_review(self):
        path = self.root / 'profile.json'
        profile = json.loads(path.read_text(encoding='utf-8'))
        profile['search']['review_queue'] = True
        profile['work_rules'].update(home_country='Uruguay', authorized_countries=['Uruguay'])
        path.write_text(json.dumps(profile), encoding='utf-8')
        return profile

    def test_legacy_clock_and_explicit_zone(self):
        clock = self.dr.preferences.DailyClock({'at': '09:30'}, '-03:00')
        instant = datetime(2026, 3, 11, 2, 30, tzinfo=timezone.utc)
        self.assertEqual(clock.current(instant).isoformat(), '2026-03-10T23:30:00-03:00')
        self.assertEqual(clock.schedule(False), ['09:30'])
        self.assertEqual(clock.schedule(True), ['06:00', '22:00'])
        madrid = self.dr.preferences.DailyClock({'timezone': 'Europe/Madrid', 'times': ['02:30']}, '-03:00')
        for hour in (0, 1):
            now = madrid.current(datetime(2026, 10, 25, hour, 40 if not hour else 10, tzinfo=timezone.utc))
            self.assertEqual(madrid.slot(now, madrid.schedule(False)), datetime(2026, 10, 25, 2, 30))

    def test_stage_history_reads_naive_and_utc_timestamps_in_the_same_zone(self):
        server = fixtures.load_module('clock_server_test', fixtures.DASH / 'server.py')
        with closing(sqlite3.connect(':memory:')) as db:
            db.executescript("""
                CREATE TABLE jobs (id, sheet, row, status, first_seen);
                CREATE TABLE moves (id, job_id, from_status, to_status, at);
                INSERT INTO jobs VALUES (1, 'Jobs', 2, 'Apply', '2026-03-09T00:45:00');
                INSERT INTO moves VALUES (1, 1, 'Tracked', 'Apply', '2026-03-11T01:00:00+00:00');
            """)
            history, activity = server.stage_history(
                db, [{'name': 'Tracked', 'id': 'tracked'}, {'name': 'Apply', 'id': 'apply'}],
                self.dr.preferences.DailyClock({'timezone': 'America/Montevideo'}), {'Jobs|2'})
        self.assertEqual([row['date'] for row in history], ['2026-03-09', '2026-03-10'])
        self.assertEqual([row['date'] for row in activity], ['2026-03-10', '2026-03-09'])

    def test_manual_setup_and_legacy_install(self):
        setup = self.dr.daily_search.profiles
        arguments = ['search_profile.py', '--starter', str(self.root / 'profile.json'),
                     '--output', str(self.root / 'new' / 'profile.json')]
        (self.root / 'new').mkdir()
        with patch.object(fixtures.sys, 'argv', arguments):
            setup.main()
        self.assertEqual(self.dr.configuration(self.root / 'new')['times'], [])
        self.assertEqual(self.dr.configuration(self.root)['times'], ['06:00', '22:00'])
        self.settings(times=[])
        self.assertEqual(self.run_daily()['status'], 'manual_only')
        self.assertFalse(self.record.exists())
        result = self.run_daily(trigger='manual')
        self.assertEqual(result['phases']['land']['status'], 'skipped')
        self.assertEqual(self.dr.status(self.record, daily_clock=self.dr.preferences.DailyClock({'times': []}))['state'],
                         'manual_only')

    def test_catch_up_uses_yesterdays_slot_and_records_missed_morning(self):
        self.profile_for_review()
        self.settings(timezone='America/Montevideo', times=['06:00', '22:00'], catch_up='latest')
        instant = datetime(2026, 3, 11, 3, 30, tzinfo=timezone.utc)
        with (patch.object(self.dr.ai_shadow, 'run', return_value='Review updated.') as review,
              patch.object(self.dr.recheck, 'recheck', return_value=dict(checked=0, closed=[], not_checked=[],
                                                                        errors=[])) as recheck,
              patch.object(self.dr.judge, 'judge_pending', wraps=self.dr.judge.judge_pending) as judge):
            result = self.run_daily(instant)
            self.assertEqual(self.run_daily(instant)['status'], 'up_to_date')
        slot = date(2026, 3, 10)
        self.assertEqual((review.call_args.args[2], recheck.call_args.args[2], judge.call_args.args[3]), (slot,) * 3)
        self.assertEqual(result['slot'], '2026-03-10T22:00')
        self.assertEqual(result['phases']['land']['status'], 'skipped')
        snapshot = json.loads((self.work / 'daily-runs' / (result['run_id'] + '.json')).read_text(encoding='utf-8'))
        self.assertEqual(snapshot['metadata']['date'], slot.isoformat())
        self.assertIsNone(datetime.fromisoformat(snapshot['metadata']['read_at']).tzinfo)
        status = self.dr.status(self.record, instant, daily_clock=self.dr.preferences.DailyClock(
            {'timezone': 'America/Montevideo', 'times': ['06:00', '22:00']}), review=True)
        self.assertEqual(status['missed_slots'], ['2026-03-10T06:00'])
        self.assertIn('today', status['message'])

    def test_snapshot_resume_rejects_old_and_changed_settings(self):
        self.profile_for_review()
        path = self.root / 'settings.json'
        with (patch.object(self.dr.ai_shadow, 'run', return_value='Review updated.') as review,
              patch.object(self.dr.recheck, 'recheck', side_effect=OSError('temporary'))):
            with patch.object(self.dr.traceback, 'print_exc'):
                result = self.run_daily()
                self.run_daily()
                self.assertEqual(review.call_count, 1)
                path.write_text(json.dumps({'no_automatic_read_hosts': ['jobs.example.org']}), encoding='utf-8')
                self.run_daily()
                self.assertEqual(review.call_count, 2)
                snapshot = self.work / 'daily-runs' / (result['run_id'] + '.json')
                old = json.loads(snapshot.read_text(encoding='utf-8'))
                del old['settings_fingerprint']
                snapshot.write_text(json.dumps(old), encoding='utf-8')
                self.run_daily()
                self.assertEqual(review.call_count, 3)

    def test_judge_cache_includes_effective_settings(self):
        profile = self.dr.load_profile(self.root)
        judge = self.dr.judge
        posting = dict(title='Analyst', company='Example Company', place='Remote', description='Review reporting.')
        def key(settings):
            prefs = self.dr.preferences.resolve(profile, settings)
            return judge.cache_key(posting, profile, 'evidence', settings_fingerprint=prefs.result_fingerprint(profile))
        self.assertNotEqual(key({}), key({'no_automatic_read_hosts': ['jobs.example.org']}))
        self.assertEqual(key({}), key({'daily_run': {'timezone': 'local'}}))

    def test_provider_resolution_and_legacy_override(self):
        for accounts, chosen in ((set(), None), ({'claude'}, 'claude'), ({'codex'}, 'codex'),
                                 ({'claude', 'codex'}, None)):
            with self.subTest(accounts=accounts):
                self.account_probe.return_value = accounts
                self.assertEqual(self.dr.configuration(self.root)['judge_ai'], chosen)
        self.settings(judge_ai='claude')
        self.assertEqual(self.dr.configuration(self.root)['judge_ai'], 'claude')
        values = dict(ai=dict(provider='claude'), daily_run=dict(judge_ai='codex'))
        prefs, _ = self.dr.configured_preferences(self.root, None, values)
        self.assertEqual((prefs.ai['provider'], prefs.daily_run['judge_ai']), ('claude', 'codex'))

    def test_single_job_cli_uses_saved_provider_and_loads_profile(self):
        self.dr.settings.save_ai_provider(self.root, 'claude')
        judge = self.dr.judge
        report = dict(results=[], skipped_jobs=[], failed=[], ai_unavailable=False, pending=0)
        with (patch.object(fixtures.sys, 'argv', ['judge.py', '--job', '1']),
              patch.object(judge, 'judge_pending', return_value=report) as run):
            self.assertEqual(judge.main(), 1)
        self.assertEqual(run.call_args.args[1]['id'], self.dr.load_profile(self.root)['id'])
        self.assertEqual(run.call_args.kwargs['model'], 'claude-cli')

    def test_claude_only_scheduled_judge_gets_the_slot_date(self):
        self.account_probe.return_value = {'claude'}
        self.profile_for_review()
        self.settings(judge_ai=None)
        def review(*args, **kwargs):
            self.assertEqual(args[7]('Search plan', {'type': 'object'}), {})
            return 'Updated.'

        def judge_pending(*args, **kwargs):
            self.assertEqual(args[5]('Judgement', {'type': 'object'}), {})
            return dict(postings_read=0, posting_read_issues=[], ai_unavailable=False, judged=0,
                        pending=0, failed=[], skipped_jobs=[], backed_off=[])

        with (patch.object(self.dr.ai_shadow, 'run', side_effect=review),
              patch.object(self.dr.judge, 'judge_pending', side_effect=judge_pending) as judge,
              patch.object(self.dr.judge.seam, 'run_claude_cli', return_value={}) as cli):
            result = self.run_daily(complete=None)
        self.assertEqual(result['phases']['judge']['status'], 'done')
        self.assertEqual(judge.call_args.kwargs['model'], 'claude-cli')
        self.assertEqual(judge.call_args.args[3], date(2026, 3, 10))
        self.assertEqual([call.args[0] for call in cli.call_args_list], ['Search plan', 'Judgement'])

    def test_agent_dispatch_shares_provider_resolution(self):
        profile = self.profile_for_review()
        engines = self.dr.ai_shadow.engines
        plan = dict(queries=[], employers=[], filters=[])
        settings = dict(agent_search=dict(enabled=True))
        original = engines.load
        module = original('agent_search')
        with patch.object(engines, 'load', side_effect=lambda name: module if name == 'agent_search' else original(name)):
            with patch.object(module.ClaudeAgent, 'read', return_value=([], 'Claude used')) as adapter:
                for providers, reason in (({'claude'}, 'Claude used'),
                                          ({'codex', 'claude'}, self.dr.judge.seam.CHOOSE_PROVIDER)):
                    self.account_probe.return_value = providers
                    prefs, _ = self.dr.configured_preferences(self.root, profile, {})
                    batches = engines.find(profile, plan, date(2026, 3, 10), self.work / 'search-backlog.sqlite3',
                                           settings, prefs=prefs, selected_sources=['agent_search'],
                                           profile_root=self.root)
                    self.assertEqual(next(batch[-1] for batch in batches if batch[0] == 'agent_search'), reason)
                adapter.assert_called_once()

    def test_claude_usage_and_openai_unpriced_plan(self):
        agent = self.dr.agent_search
        self.assertEqual(agent.choose_model('plan', 'plan-model', {}, ['gpt-5-mini', 'plan-model']), ('plan-model', None))
        usage = agent.Usage(self.work / 'ai-usage.sqlite3', 'fixture', date(2026, 3, 10), 'run')
        envelope = dict(modelUsage={'claude-fixture': {'webSearchRequests': 2}}, total_cost_usd=0.05,
                        structured_output={'jobs': [dict(url='https://example.org/jobs/1', company='Example Company',
                                                         title='Analyst', reason='Reporting work')]})
        completed = subprocess.CompletedProcess([], 0, stdout=json.dumps(envelope), stderr='')
        with (patch.object(agent.seam.shutil, 'which', return_value='claude.exe'),
              patch.object(agent.seam.subprocess, 'run', return_value=completed) as run):
            rows, _ = agent.ClaudeAgent.read(self.root, 'fixture', {'claude_model': 'haiku'}, usage,
                                           {}, lambda *_args, **_kwargs: True, lambda link: link,
                                           prefs=self.dr.preferences.resolve())
        args = run.call_args.args[0]
        self.assertEqual(args[args.index('--tools') + 1], 'WebSearch')
        self.assertEqual(args[args.index('--model') + 1], 'haiku')
        self.assertEqual([row['title'] for row in rows], ['Analyst'])
        with closing(sqlite3.connect(usage.path)) as db:
            self.assertEqual(db.execute('SELECT searches, nanodollars, pending FROM agent_search_usage').fetchone(),
                             (2, 50_000_000, 0))


if __name__ == '__main__':
    unittest.main()
