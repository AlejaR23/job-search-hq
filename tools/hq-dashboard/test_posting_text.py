"""Paired fixtures for the posting parsers and their search entry points."""
from datetime import date
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch


HERE = Path(__file__).resolve().parent
DAY = date(2026, 12, 6)


def load(name, folder=HERE):
    spec = spec_from_file_location(name, folder / (name + '.py'))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


search = load('daily_search')
text = search.boards.posting_text
engines = load('search_engines')
judge = load('judge', HERE.parent / 'tracker')
recheck = load('recheck', HERE.parent / 'tracker')
shadow = load('ai_shadow')
links = recheck.posting_reader()


class LanguagePacks(unittest.TestCase):
    def test_board_text_and_relative_dates(self):
        for language, location, posted, wrong in (
            ('en', 'Remote · Worldwide', 'Posted 3 days ago', 'es'),
            ('es', 'Remoto · Todo el mundo', 'Publicado hace 3 días', 'en'),
        ):
            with self.subTest(language=language):
                profile = dict(search={'posting_languages': [language]},
                               work_rules=dict(home_country='Uruguay', authorized_countries=[],
                                               remote_regions=[], sponsorship_needed=False))
                raw = dict(title='Analyst', location={'name': location}, content='Data analysis')
                board = dict(provider='greenhouse', company='Example', board='example', label='Example')
                raw.update(id=123, absolute_url='https://example.org/jobs/123')
                result = search.boards.normalize(board, raw, DAY.isoformat(), languages=[language])
                self.assertTrue(result['remote'])
                self.assertFalse(search.boards.normalize(board, raw, DAY.isoformat(), languages=[wrong])['remote'])
                self.assertEqual(search.place_facts(profile, dict(result, title=result['role'], place_text=location))[0], 'ok')
                self.assertEqual(search.boards.workday_date(posted, DAY, [language]), '2026-12-03')
                self.assertEqual(search.boards.workday_date(posted, DAY, [wrong]), '')
        self.assertEqual(search.boards.workday_date('publicado hoy', DAY), DAY.isoformat())
        self.assertFalse(text.remote_location('posibilidad remota de viajar'))
        self.assertFalse(text.remote_location('no es un trabajo remoto', ['es']))

    def test_relocation_offers_stay_in_scope_for_users_who_want_them(self):
        for language, offer, refusal in (
            ('en', 'We offer relocation assistance.', 'No relocation assistance.'),
            ('es', 'Te ayudamos a mudarte a Madrid.', 'No ofrecemos apoyo de reubicación.'),
        ):
            with self.subTest(language=language):
                profile = dict(search={'posting_languages': [language], 'exclude_companies': [], 'exclude_titles': []},
                               work_rules=dict(home_country='Uruguay', authorized_countries=[], remote_regions=[],
                                               sponsorship_needed=False, relocation_wish=True,
                                               show_unconfirmed_places=False))
                job = dict(open=True, posted_on=DAY.isoformat(), first_seen=DAY.isoformat(), date_source='greenhouse',
                           provider='greenhouse', company='Example', title='Research Analyst',
                           place_text='Madrid, Spain', remote=False)
                self.assertTrue(search.relocation_match(profile, offer))
                self.assertFalse(search.relocation_match(profile, refusal))
                self.assertFalse(search.hide_unconfirmed_place(profile, 'check', offer))
                self.assertEqual(search.posting_facts(profile, dict(job, description=offer), DAY), search.KEPT_FOR_REVIEW)
                self.assertNotEqual(search.posting_facts(profile, dict(job, description=refusal), DAY), search.KEPT_FOR_REVIEW)
                profile['work_rules']['relocation_wish'] = False
                self.assertTrue(search.hide_unconfirmed_place(profile, 'check', offer))
        self.assertFalse(text.offers_help('Disponibilidad para reubicación por cuenta propia.', ['es']))
        self.assertFalse(text.offers_help('Apoyo de reubicación no disponible.', ['es']))
        # A bare mention keeps the posting, as English "relocation" always has.
        self.assertTrue(text.offers_help('Posibilidad de reubicación a Madrid.', ['es'], check_relocation_refusals=True))
        self.assertTrue(text.visa_refused('No se ofrece patrocinio de visa.', ['es']))
        self.assertTrue(text.offers_help('No se ofrece patrocinio de visa, pero ofrecemos ayuda para la mudanza.',
                                         ['es'], check_relocation_refusals=True))

    def test_approved_year_filter_and_manual_keywords(self):
        filters = [{'kind': 'years_maximum', 'value': '3'}]
        for language, description in (('en', '5 years of experience.'), ('es', '5 años de experiencia.')):
            with self.subTest(language=language):
                self.assertIn('5 years', shadow.extra_filter_reason(dict(description=description), filters, [language]))
        self.assertEqual(shadow.extra_filter_reason(dict(description='5 años de experiencia.'), filters, ['en']), '')
        self.assertEqual(text.experience_years('La empresa se fundó hace 5 años.', ['es']), [])
        self.assertEqual(search.boards.keywords('OR nurse', ['en']), ('or', 'nurse'))
        self.assertEqual(search.boards.keywords('ingeniero de datos', ['es']), ('ingeniero', 'datos'))
        self.assertFalse(search.boards.matches(dict(role='Gerente de ventas', location='Madrid'),
                                              dict(query='ingeniero de datos', location='', remote=False), ['es']))

    def test_positive_posting_evidence_and_walls(self):
        for language, closed, wall, title, generic in (
            ('en', 'We are no longer accepting applications.', 'Please sign in to continue.',
             'Research Analyst', 'Careers at Example. Explore our team and apply now.'),
            ('es', 'Ya no se aceptan solicitudes.', 'Inicia sesión para continuar.',
             'Analista de datos', 'Explora nuestras vacantes. Postúlate ahora.'),
        ):
            with self.subTest(language=language):
                self.assertEqual(recheck.classify(200, closed, title=title, languages=[language]),
                                 ('closed_text', closed))
                self.assertEqual(recheck.classify(200, wall + '\n' + title, title=title, languages=[language])[0],
                                 'unclear')
                self.assertEqual(recheck.classify(200, generic, title=title, languages=[language])[0], 'unclear')
                self.assertEqual(recheck.classify(200, title + '\n' + generic, title=title, languages=[language]),
                                 ('open', ''))
        self.assertEqual(recheck.classify(200, 'Si la vacante está cerrada, revisa otras ofertas.',
                                          languages=['es'])[0], 'unclear')
        self.assertEqual(recheck.classify(200, 'Ya no se aceptan solicitudes.', languages=['en'])[0], 'unclear')
        self.assertFalse(text.blocked_page('El equipo inicia sesión en el sistema cada mañana.', ['es']))
        self.assertEqual(recheck.classify(200, 'Analista de datos\nPágina no encontrada',
                                          title='Analista de datos', languages=['es'])[0], 'unclear')
        body = '<script type="application/ld+json">{"@type":"JobPosting","title":"Analista","description":"Análisis de datos"}</script>'
        with patch.object(links, '_get', return_value=(200, 'text/html', body)), \
                patch.object(links, 'browser_reader') as browser:
            code, rendered = links.fetch_status_text('https://example.org/jobs/1')
        self.assertEqual(recheck.classify(code, rendered), ('open', ''))
        browser.assert_not_called()

    def test_source_adapters(self):
        self.assertEqual(text.feed_title('Especialista en datos', ['es']), ('Especialista en datos', ''))
        query = [dict(words='analyst', place='')]
        for language, directory, title, subject, title_label, company_label, age, separator in (
            ('en', 'careers', 'Research Analyst at Example', 'Job alert', 'Job title', 'Company', '3 days ago', 'at'),
            ('es', 'vacantes', 'Research Analyst en Example', 'Alerta de empleo', 'Título del puesto', 'Empresa',
             'Hace 3 días', 'en'),
        ):
            with self.subTest(language=language), TemporaryDirectory() as folder:
                lead = 'https://example.org/postings/1'
                feed = f'<rss><channel><item><title>{title}</title><link>{lead}</link><pubDate>{age}</pubDate></item></channel></rss>'
                rss = engines.load('rss_feeds')
                row, = rss.read(Mock(return_value=feed), query, {'urls': ['https://example.org/feed.xml']},
                                day=DAY, languages=[language])
                self.assertEqual((row['title'], row['company']), ('Research Analyst', 'Example'))
                jobsdato = engines.load('jobsdato')
                markdown = f'## [Research Analyst](https://jobsdato.com/job/research-analyst-{separator}-example)\n{age}'
                row, = jobsdato.read(Mock(return_value=markdown), query, {}, day=DAY, languages=[language])
                self.assertEqual((row['posted_on'], row['company']), ('2026-12-03', 'example'))
                alert = Path(folder) / 'alert.eml'
                alert.write_text(f'Subject: {subject}\nContent-Type: text/plain; charset=utf-8\n\n'
                                 f'{title_label}: Research Analyst\n{company_label}: Example\n'
                                 'https://www.linkedin.com/jobs/view/123\n', encoding='utf-8')
                row, = engines.load('linkedin').read(None, query, {'path': str(alert)}, languages=[language])
                self.assertEqual((row['title'], row['company']), ('Research Analyst', 'Example'))
                path = f'https://example.org/{directory}/1'
                home = 'https://example.org/'
                fetch = Mock(side_effect=lambda url: (200, 'text/html', f'<a href="{path}">Role</a>', url))
                engines.careers.read(fetch, [home], DAY, languages=[language])
                self.assertEqual([call.args[0] for call in fetch.call_args_list], [home, path])

    def test_evidence_values_and_reply_language(self):
        for language, dates, level, missing in (
            ('en', 'Jan 2020 to present', 'Verified', 'No evidence was found.'),
            ('es', 'ene 2020 a actualidad', 'Verificada', 'No hay evidencia del requisito.'),
        ):
            with self.subTest(language=language), TemporaryDirectory() as folder:
                bank = Path(folder) / 'evidence'
                bank.mkdir()
                (bank / 'E-001.md').write_text(f'# E-001 Research\n- Level: {level}\n'
                                              f'- Role: Analyst | Example | {dates}\n', encoding='utf-8')
                evidence = judge.judge_evidence(folder)
                self.assertEqual(judge.work_history({}, evidence)['R1']['start'], '2020-01-01')
                self.assertEqual(judge.work_history({}, evidence)['R1']['end'], 'present')
                self.assertTrue(judge.only_missing(missing))
                reply = text.reply_language(None, f'{language}-UY,en;q=0.5')
                prompt = judge.build_prompt({}, {}, evidence, review_choices=[], reply=reply)
                self.assertIn(f'one plain {text.PACKS[language]["name"]} sentence', prompt)
        self.assertFalse(judge.only_missing('No hay evidencia de ese nivel, pero sí consta un nivel inferior.'))
        self.assertEqual(text.reply_language('en', 'es-UY'), 'en')
        self.assertEqual(text.reply_language(None, 'es;q=0.3,en;q=0.9'), 'en')
        self.assertEqual(text.reply_language(None, 'fr-FR'), 'en')
        tasks = load('ai_tasks')
        prompt = tasks.prompt_for('analyze', {}, {'entries': [], 'rules': ''}, reply=text.reply_language(None, 'es-UY'))
        self.assertIn('Write explanations, notes and flags in Spanish.', prompt)


if __name__ == '__main__':
    unittest.main()
