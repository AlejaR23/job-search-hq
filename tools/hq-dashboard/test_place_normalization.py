from datetime import date
import importlib.util
import json
from pathlib import Path
import unittest


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('place_review', HERE / 'ai_shadow.py')
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)
search = review.search
DAY = date(2026, 6, 1)


def profile(country, *, regions=(), aliases=None, relocation=False):
    return dict(work_rules=dict(home_country=country, authorized_countries=[], remote_regions=list(regions),
                                sponsorship_needed=True, location_aliases=aliases or {},
                                show_unconfirmed_places=False, relocation_wish=relocation),
                goals={'lanes': [{'id': 'ops', 'titles': ['Analyst'], 'duties': []}]},
                search={'exclude_companies': [], 'exclude_titles': []})


def posting(location, **values):
    return dict(dict(company='Example Works', title='Operations Analyst', provider='greenhouse',
                     place_text=location, description='', remote=False, open=True,
                     link='https://exampleworks.invalid/careers/1',
                     posted_on=DAY.isoformat(), date_source='greenhouse'), **values)


class PlaceTest(unittest.TestCase):
    def test_lowercase_and_country_collisions(self):
        for label, market in [('Bogotá, co', 'CO'), ('Lima, PE', 'Perú'), ('Berlín, DE', 'Alemania'),
                              ('Mumbai, IN', 'India'), ('Ciudad de Panamá, PA', 'PA'), ('Montevideo, uy', 'UY')]:
            with self.subTest(label=label):
                self.assertEqual(search.place_facts(profile(market), posting(label))[0], 'ok')
        for label, market in [('Denver, CO', 'CO'), ('Pittsburgh, PA', 'PA'), ('Unknown, IN', 'IN')]:
            with self.subTest(label=label):
                self.assertEqual(search.place_facts(profile(market), posting(label))[0], 'check')

    def test_structured_country_aliases_and_region(self):
        job = posting('Remote', provider='workable_search', remote=True, applicant_countries=['Spain'])
        self.assertEqual(search.place_facts(profile('España'), job)[0], 'ok')
        job = posting('Madrid hub', remote=False)
        self.assertEqual(search.place_facts(profile('ES', aliases={'Madrid hub': 'ES'}), job)[0], 'ok')
        job = posting('Remote - América Latina', remote=True)
        self.assertEqual(search.place_facts(profile('ES', regions=['LATAM']), job)[0], 'ok')
        facets, covered = search.boards.country_facet(
            [{'facetParameter': 'country', 'values': [{'id': 'es-id', 'descriptor': 'Spain'}]}],
            {'españa': 'España'})
        self.assertEqual((facets, covered), ({'country': ['es-id']}, {'españa'}))

    def test_relocation_offers_abroad_stay_eligible(self):
        user = profile('UY', relocation=True)
        for phrase in ('reubicación', 'apoyo de reubicación', 'paquete de reubicación', 'patrocinio de visa'):
            job = posting('Madrid, Spain', description=f'Ofrecemos {phrase}.', first_seen=DAY.isoformat())
            with self.subTest(phrase=phrase):
                self.assertEqual(review.fact_reason(user, job, DAY), '')
                self.assertEqual(search.posting_facts(user, job, DAY), search.KEPT_FOR_REVIEW)
                self.assertFalse(search.hide_unconfirmed_place(user, 'check', job['description']))
        self.assertFalse(search.offers_help('No ofrecemos reubicación.'))
        self.assertFalse(search.offers_help('No se ofrece patrocinio de visa.'))

    def test_job_posting_markup_needs_employer_provenance(self):
        careers = review.engines.careers
        urls = ['https://regional-listings.invalid/jobs/1',
                'https://careers.example-works.invalid/jobs/1',
                'https://boards.greenhouse.io/exampleworks/jobs/1']
        raw = dict({'@type': 'JobPosting'}, hiringOrganization={'name': 'Example Works Ltd'},
                   title='Operations Analyst', datePosted=DAY.isoformat())
        page = f'<script type="application/ld+json">{json.dumps(raw)}</script>'
        jobs, _, _, _ = careers.read(lambda url: (200, 'text/html', page), urls, DAY)
        self.assertEqual([(job['open'], job.get('lead', False)) for job in jobs],
                         [(False, True), (True, False), (True, False)])
        self.assertTrue(careers.is_lead(urls[1], ['example-works.invalid']))
        self.assertFalse(careers.employer_provenance(
            'https://example-works.listings.invalid/jobs/1', 'Example Works'))


if __name__ == '__main__':
    unittest.main()
