from datetime import date
import importlib.util
from pathlib import Path
import unittest
from urllib.parse import parse_qs, urlsplit


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('posting_age_review', HERE / 'ai_shadow.py')
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)
DAY = date(2026, 5, 31)


class AgeTest(unittest.TestCase):
    def setUp(self):
        self.profile = {
            'id': 'example',
            'search': {'max_posting_age_days': 30, 'exclude_titles': [], 'exclude_companies': []},
            'goals': {'lanes': [{'id': 'ops', 'titles': ['Analyst'], 'duties': []}]},
            'work_rules': {'home_country': 'Uruguay', 'authorized_countries': [],
                           'sponsorship_needed': False, 'remote_regions': []},
        }

    def test_request_windows(self):
        requests = []

        def capture(method, url, **kwargs):
            requests.append(parse_qs(urlsplit(url).query))
            return {'results': []}

        prefs = review.search.preferences.resolve(self.profile)
        review.engines.load('adzuna').read(
            capture, [{'words': 'Analyst', 'place': 'Madrid'}],
            {'key': 'fixture', 'id': 'fixture', 'country': 'es'},
            max_age_days=prefs.posting_age_days('review'))
        self.assertEqual(requests.pop()['max_days_old'], ['30'])

        def workable_fetch(method, url, **kwargs):
            capture(method, url)
            return 'Found **0** matching jobs.' if 'location' in requests[-1] else 'Found **100** matching jobs.'

        review.search.workable.read(self.profile, ['Analyst'], DAY, review.search.boards,
                                    workable_fetch, lambda job: False)
        self.assertEqual([r['day_range'] for r in requests], [['30'], ['30'], ['30']])
        instructions = review.engines.load('agent_search').posting_instructions(DAY, prefs)
        self.assertIn('last 30 days', instructions)
        self.assertIn('return otherwise matching leads with a missing date', instructions)
        self.profile['search']['allow_undated_leads'] = False
        agent = review.engines.load('agent_search')
        opted_out = review.search.preferences.resolve(self.profile)
        denied = agent.posting_instructions(DAY, opted_out)
        self.assertNotIn('Exception to the date rule', denied)
        self.assertIn('posted_on', denied)
        self.assertTrue(agent.valid_posting_day('2026-05-11', DAY.isoformat(), opted_out))
        self.assertFalse(agent.valid_posting_day(None, DAY.isoformat(), opted_out))
        self.assertFalse(agent.valid_posting_day('2026-04-29', DAY.isoformat(), opted_out))

    def test_confirmed_twenty_day_posting_passes_only_with_wider_window(self):
        job = dict(open=True, link='https://example.invalid/jobs/1', posted_on='2026-05-11',
                   first_seen='2026-05-31', date_source='greenhouse', company='Example',
                   title='Operations Analyst', place_text='Montevideo, UY', remote=False, description='')
        self.assertEqual(review.fact_reason(self.profile, job, DAY), '')
        self.profile['search'].pop('max_posting_age_days')
        self.assertIn('14 days', review.fact_reason(self.profile, job, DAY))
        self.assertFalse(review.search.too_old(job, DAY))

    def test_opt_in_posting_date_keeps_recent_repost(self):
        freshness = review.landing.freshness
        self.assertEqual(freshness.age_days('2026-05-30', '2026-03-22', DAY), 70)
        self.profile['search']['date_basis'] = 'posting_date'
        prefs = review.search.preferences.resolve(self.profile, {'tracker': {'archive_after_days': 30}})
        self.assertEqual(freshness.age_days('2026-05-30', '2026-03-22', DAY, prefs=prefs), 1)
        self.assertEqual(freshness.age_days('2026-05-30', '2026-03-22', DAY, prefs=prefs,
                                           date_source='first_seen'), 70)
        self.assertEqual(prefs.tracker['archive_after_days'], 30)


if __name__ == '__main__':
    unittest.main()
