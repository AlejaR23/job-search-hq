import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('user_prefs', HERE / 'user_prefs.py')
prefs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prefs)


class PreferencesTest(unittest.TestCase):
    def test_neutral_defaults_and_legacy_windows(self):
        result = prefs.resolve({'goals': {'lanes': [{}, {}]}})
        self.assertEqual(result.search, {
            'max_posting_age_days': 14, 'allow_undated_leads': True, 'sources': None,
            'market_priority': [], 'posting_languages': [], 'lead_hosts': [],
            'feedback_window_days': 60, 'date_basis': 'earliest',
        })
        self.assertEqual([result.posting_age_days(path) for path in ('review', 'legacy', 'landing')],
                         [14, 45, 45])
        self.assertEqual(result.work_rules, {'work_modes': [], 'location_aliases': {},
                         'languages': [], 'home_country_code': None, 'authorized_country_codes': []})
        self.assertEqual(result.goals, {'lanes': [{'priority': 0}, {'priority': 1}],
                                       'seniority': {'stretch_gap_years': 2}})
        self.assertEqual(result.review, {'rules': []})
        self.assertEqual(result.recommendations, {'want_weight': 0})
        self.assertEqual(result.no_automatic_read_hosts, [])
        self.assertEqual(result.tracker, {'archive_after_days': 60})
        self.assertEqual(result.ui, {'language': None})
        self.assertEqual(result.ai, {'provider': None})
        self.assertEqual(result.daily_run, {'judge_ai': None, 'timezone': 'local',
                                           'times': ['06:00', '22:00'], 'catch_up': 'latest'})

    def test_names_and_codes_coexist_and_explicit_values_win(self):
        profile = {'work_rules': {'home_country': 'España', 'authorized_countries': ['uy', 'Uruguay']},
                   'search': {'sources': [], 'landing_max_age_days': 30}}
        result = prefs.resolve(profile, {'daily_run': {'times': [], 'at': '08:30'}},
                               connected_accounts=['claude'])
        self.assertEqual(result.work_rules['home_country'], 'España')
        self.assertEqual(result.work_rules['home_country_code'], 'ES')
        self.assertEqual(result.work_rules['authorized_countries'], ['uy', 'Uruguay'])
        self.assertEqual(result.work_rules['authorized_country_codes'], ['UY'])
        self.assertEqual(result.search['sources'], [])
        self.assertEqual(result.posting_age_days('legacy'), 30)
        self.assertEqual(result.daily_run['times'], [])
        self.assertEqual(result.daily_run['at'], '08:30')
        self.assertEqual(result.daily_run['judge_ai'], 'claude')
        self.assertIsNone(prefs.resolve(connected_accounts=['codex', 'claude']).ai['provider'])
        profile['search']['max_posting_age_days'] = 20
        self.assertEqual(prefs.resolve(profile).posting_age_days('landing'), 20)

    def test_resolver_merges_engine_settings_without_switching_legacy_loader(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            values = {'search_engines': {'agent_search': {'enabled': True}, 'adzuna': {'markets': {'UY': 'uy'}}}}
            (root / 'settings.json').write_text(json.dumps(values), encoding='utf-8')
            result = prefs.resolve(root=root)
            self.assertTrue(result.search_engines['agent_search']['enabled'])
            self.assertIn('model', result.search_engines['agent_search'])
            self.assertIn('rss_feeds', result.search_engines)
            self.assertEqual(result.search_engines['adzuna']['markets'], {'UY': 'uy'})
            self.assertEqual(result.search_engines['adzuna']['locales'], {})
            self.assertEqual(result.no_automatic_read_hosts, [])
            config = prefs._component('hq_settings')
            raw = config.load(root, defaults_root=config.app_root())
            self.assertEqual(raw['search_engines'], values['search_engines'])

    def test_malformed_preferences_are_reported_where_loaded(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            profile = json.loads((HERE.parents[1] / 'examples' / 'profile-example-operations.json')
                                 .read_text(encoding='utf-8'))
            profile['search'].update(max_posting_age_days=True, allow_undated_leads='false', date_basis='latest')
            (root / 'profile.json').write_text(json.dumps(profile), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'max_posting_age_days.*allow_undated_leads.*date_basis'):
                prefs.resolve(root=root)
            (root / 'profile.json').unlink()
            for settings, field in (
                ({'tracker': {'archive_after_days': 0}}, 'archive_after_days'),
                ({'ai': {'provider': 'unknown'}}, 'ai.provider'),
                ({'daily_run': {'timezone': 'Never/There'}}, 'daily_run.timezone'),
                ({'search_engines': {'careerjet': {'locales': []}}}, 'locales'),
            ):
                with self.subTest(field=field):
                    (root / 'settings.json').write_text(json.dumps(settings), encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, field):
                        prefs.resolve(root=root)


if __name__ == '__main__':
    unittest.main()
