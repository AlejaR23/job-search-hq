from datetime import date, timedelta
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import openpyxl


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


shadow = load('ai_shadow')
engines = shadow.engines
search = engines.search
DAY = date(2026, 12, 6)
EMPTY_PLAN = dict(queries=[], employers=[], filters=[])


class SourcesAndMarkets(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.queue = self.root / 'queue.sqlite3'
        self.profile = load('test_search_profile').minimal()
        self.profile['work_rules'].update(home_country='Uruguay', authorized_countries=['Spain'],
                                          work_modes=[], remote_regions=[])
        self.profile['goals']['lanes'][0].update(titles=['Research Analyst'], duties=[])
        self.profile['search']['companies'] = []

    def test_source_states_and_new_profile_starter(self):
        prefs = search.preferences.resolve(self.profile)
        self.assertEqual(prefs.effective_sources(engines.NAMES), engines.NAMES)
        self.profile['search']['sources'] = []

        def unexpected(*args, **kwargs):
            self.fail('A source was read despite the explicit empty list.')

        batches = engines.find(self.profile, EMPTY_PLAN, DAY, self.queue, {}, api=unexpected)
        self.assertEqual({row[0] for row in batches}, set(engines.NAMES))
        self.assertTrue(all('not selected' in row[-1] for row in batches))
        self.profile['search'].pop('sources')
        self.profile['work_rules']['work_modes'] = ['on-site']
        starter = search.profiles.starter_profile(self.profile)
        self.assertIn('workable_search', starter['search']['sources'])
        self.assertNotIn('remotive', starter['search']['sources'])
        self.assertNotIn('sources', self.profile['search'])

    def test_per_country_resolution_and_rejected_locale(self):
        self.profile['search']['sources'] = ['adzuna', 'careerjet']
        self.profile['search']['market_priority'] = ['UY', 'ES']
        calls = []

        def api(method, url, *args, **kwargs):
            request = urlsplit(url)
            if request.hostname == 'api.adzuna.com':
                calls.append(request.path)
                return {'results': []}
            locale = parse_qs(request.query)['locale_code'][0]
            calls.append(locale)
            if locale == 'es_UY':
                raise HTTPError(url, 403, 'Fixture refusal', {}, None)
            return {'jobs': []}

        settings = {'adzuna': {'id': 'fixture-id', 'key': 'fixture-key'}, 'careerjet': {'key': 'fixture-key'}}
        batches = engines.find(self.profile, EMPTY_PLAN, DAY, self.queue, settings, api=api)
        self.assertEqual(calls, ['/v1/api/jobs/es/search/1', 'es_UY', 'es_ES'])
        reasons = {name: reason for name, _, _, _, reason in batches}
        self.assertIn('Skipped Uruguay', reasons['adzuna'])
        self.assertIn('unverified locale es_UY', reasons['careerjet'])
        prefs = search.preferences.resolve(self.profile, {'search_engines': {
            'adzuna': {'markets': {'UY': 'es'}}, 'careerjet': {'locales': {'ES': 'en_GB'}}}})
        self.assertEqual(prefs.source_market('adzuna', 'Uruguay'), ('es', False))
        self.assertEqual(prefs.source_market('careerjet', 'Spain'), ('en_GB', False))

    def test_market_rotation_covers_every_market_under_small_budget(self):
        prefs = search.preferences.resolve(self.profile)
        markets = ('Uruguay', 'Spain', 'Germany', 'France', 'Portugal')
        rows = [dict(words=word, place=place) for word in ('Analyst', 'Coordinator') for place in markets]
        checked = set()
        for offset in range(len(markets)):
            first, second, *_ = prefs.rotate_queries(rows, DAY + timedelta(days=offset))
            self.assertNotEqual(first['place'], second['place'])
            checked.update((first['place'], second['place']))
        self.assertEqual(checked, set(markets))
        self.assertEqual({prefs.rotate_queries(rows, DAY, turn=turn)[0]['place']
                          for turn in range(len(markets))}, set(markets))
        self.profile['search']['market_priority'] = ['ES']
        self.assertEqual(search.preferences.resolve(self.profile).rotate_queries(rows, DAY)[0]['place'], 'Spain')

    def test_scheduled_review_uses_selected_source_and_workable_checks_markets(self):
        self.profile['search'].update(sources=['workable_search'], market_priority=['UY', 'ES'])
        calls = []

        def fetch(method, url, **kwargs):
            params = parse_qs(urlsplit(url).query)
            place = params.get('location', [''])[0]
            phrase = params.get('query', [''])[0]
            calls.append((place, phrase))
            if place == 'Uruguay':
                raise OSError('Fixture read failure')
            return str(0 if phrase else 20 if place else 100)

        with patch.object(search.workable.time, 'sleep'), patch.object(search.workable, 'listing_total', side_effect=int):
            result = search.run(self.profile, None, self.queue, DAY, search_fetch=fetch,
                                review_queries={name: [dict(words='Analyst', place=place)
                                                       for place in ('Uruguay', 'Spain')]
                                                for name in ('workable_search', 'himalayas', 'jobicy')})
        self.assertEqual(calls, [('', ''), ('Uruguay', ''), ('Spain', ''), ('Spain', 'Analyst')])
        summary = {name: reason for name, _, _, _, reason in result}
        self.assertIn('Uruguay', summary['workable_search'])
        self.assertIn('not selected', summary['himalayas'])
        self.assertIn('not selected', summary['jobicy'])

    def test_work_modes_and_abroad_relocation(self):
        self.profile['work_rules'].update(work_modes=['on-site'], relocation_wish=True, remote_regions=['Europe'])
        places = {row['place'] for row in engines.native_plans(self.profile)}
        self.assertNotIn('Remote', places)
        self.assertIn('Abroad with relocation', places)
        self.assertTrue(search.preferences.resolve(self.profile).source_mode_reason('remotive'))
        job = self.job('Madrid, Spain', 'spain', work_mode='remote')
        self.assertIn('work modes', shadow.fact_reason(self.profile, job, DAY))
        self.assertEqual(shadow.fact_reason(self.profile, self.job('Uruguay', 'unknown'), DAY), '')
        self.profile['work_rules']['work_modes'] = ['remote']
        foreign = self.job('Paris, France', 'france', work_mode='onsite',
                           description='We offer a relocation package.')
        self.assertEqual(shadow.fact_reason(self.profile, foreign, DAY), '')

    def job(self, place, token, **changes):
        return dict(dict(provider='greenhouse', posting_id=token, title='Research Analyst',
                        company='Example Workshop', link='https://example.invalid/jobs/' + token,
                        description='', place_text=place, remote=False, open=True,
                        posted_on=DAY.isoformat(), date_source='greenhouse'), **changes)

    def test_jobicy_multi_geo_and_requisition_per_market(self):
        self.profile['work_rules']['remote_regions'] = ['Latin America', 'Europe']
        payload = {'locations': [{'geoName': 'Latin America', 'geoSlug': 'latam'},
                                 {'geoName': 'Europe', 'geoSlug': 'europe'}]}
        requested = []

        def fetch(method, url, **kwargs):
            requested.append(url)
            return payload if url == search.discovery.JOBICY_LOCATIONS else {'jobs': []}

        with patch.object(search.discovery.time, 'sleep'):
            search.discovery.read('jobicy', self.profile, ['Research Analyst'], (), search.boards, fetch,
                                  lambda: search.connect(self.queue), day=DAY)
        self.assertEqual(len(requested), 2)
        self.assertEqual(parse_qs(urlsplit(requested[1]).query)['geo'], ['latam,europe'])
        rows = [self.job('Montevideo, Uruguay', 'uy'), self.job('Madrid, Spain', 'es'),
                self.job('ES', 'es-copy', location_countries=['ES'])]
        batch = [('configured_boards', '', rows, len(rows), '')]
        self.assertEqual(shadow.enqueue(self.profile, DAY, self.queue, None, batch), 2)
        jobs = shadow.review(self.queue, self.profile['id'], DAY)['jobs']
        skipped = next(job for job in jobs if job['link'].endswith('/uy'))
        shadow.answer_review(self.queue, self.profile['id'], [skipped['identity']], 'no')
        remaining = shadow.review(self.queue, self.profile['id'], DAY)['jobs']
        self.assertEqual(len(remaining), 1)
        self.assertIn(remaining[0]['link'].rsplit('/', 1)[-1], {'es', 'es-copy'})

    def test_accepting_same_title_in_two_markets_creates_two_tracker_rows(self):
        xlsx = self.root / 'applications-tracker.xlsx'
        workbook = openpyxl.Workbook()
        workbook.active.title = 'Jobs'
        workbook.active.append(shadow.landing.HEADER)
        workbook.save(xlsx)
        workbook.close()
        self.assertTrue(shadow.landing.store.migrate(xlsx, apply=True)['ok'])
        jobs = [self.job('Montevideo, Uruguay', 'uy'), self.job('Madrid, Spain', 'es')]
        inserted = shadow.landing.add_review(xlsx, self.profile['id'], jobs, DAY)
        self.assertNotEqual(inserted[0][0], inserted[1][0])
        self.assertEqual(shadow.landing.add_review(xlsx, self.profile['id'], jobs, DAY), inserted)

    def test_configured_rss_and_profile_host_list(self):
        self.profile['search']['sources'] = ['rss_feeds']
        url = 'https://feeds.example.invalid/jobs.xml'
        calls = []

        def fetch(method, request_url, *args, **kwargs):
            calls.append(request_url)
            return b'<rss><channel/></rss>'

        engines.find(self.profile, EMPTY_PLAN, DAY, self.queue, {}, api=fetch, profile_root=self.root)
        self.assertEqual(calls, [])
        options = {'rss_feeds': {'urls': [url]}}
        engines.find(self.profile, EMPTY_PLAN, DAY, self.queue, options, api=fetch, profile_root=self.root)
        self.assertEqual(calls, [url])
        calls.clear()
        (self.root / 'settings.json').write_text(
            json.dumps({'no_automatic_read_hosts': ['feeds.example.invalid']}), encoding='utf-8')
        batches = engines.find(self.profile, EMPTY_PLAN, DAY, self.queue, options, api=fetch, profile_root=self.root)
        self.assertEqual(calls, [])
        self.assertIn('does not allow automatic reading', next(row[-1] for row in batches if row[0] == 'rss_feeds'))

    def test_planner_cache_invalidates_and_feedback_has_a_date_window(self):
        usage = self.root / 'usage.sqlite3'
        plans = []
        plan = dict(EMPTY_PLAN, queries=[dict(engine='workable_search', words='Research Analyst',
                                             place='Uruguay', why='Profile match.')])

        def reader(profile, plan, *args):
            plans.append(plan)
            return []

        shadow.run(self.profile, {}, DAY, 'first', self.queue, None, usage, lambda *_: plan, reader=reader)
        self.assertEqual(plans[-1], plan)
        self.profile['search'].update(feedback_window_days=2, market_priority=['Spain'])

        def unavailable(*args):
            raise shadow.judge.seam.AiUnavailable()

        shadow.run(self.profile, {}, DAY, 'second', self.queue, None, usage, unavailable, reader=reader)
        self.assertEqual(plans[-1], EMPTY_PLAN)
        with shadow.database(self.queue) as db:
            for offset, at in enumerate(('', '2026-12-04', '2026-12-05', '2026-12-06')):
                db.execute("INSERT INTO choice_signals VALUES (NULL,?,?,?,?,?,'skip',?,'','shadow')",
                           (self.profile['id'], str(offset), str(offset), 'Example Workshop', '', at))
        answers = shadow.recent_choices(self.queue, None, self.profile['id'], DAY, window_days=2)
        self.assertEqual([row['title'] for row in answers], ['3', '2'])

    def test_manual_workday_detail_gate_uses_the_form_query(self):
        board = dict(label='Example Workshop', provider='workday', board='fixture',
                     host='example.wd1.myworkdayjobs.com', site='Careers', found_by='Fixture')
        self.profile['search']['companies'] = [board]
        path = self.root / 'profile.json'
        path.write_text(json.dumps(self.profile), encoding='utf-8')

        def board_rows(source, detail_match, **options):
            self.assertTrue(detail_match('Registered Nurse', ''))
            self.assertFalse(detail_match('Research Analyst', ''))
            return [dict(title='Registered Nurse', locationsText='Madrid, Spain',
                         _link='https://example.invalid/jobs/nurse')]

        profiles = search.profiles
        load_component = search.boards.load_component
        with (
            patch.object(search.boards, 'board_rows', side_effect=board_rows),
            patch.object(profiles, 'default_path', return_value=path),
            patch.object(search.boards, 'load_component',
                         side_effect=lambda name: profiles if name == 'search_profile' else load_component(name)),
        ):
            result = search.boards.discover(dict(query='nurse', location='Spain', remote=False))
        self.assertEqual([job['role'] for job in result['results']], ['Registered Nurse'])


if __name__ == '__main__':
    unittest.main()
