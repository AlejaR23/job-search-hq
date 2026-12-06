"""Read recent leads from the jobsdato agent search endpoint."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

_spec = spec_from_file_location('source_preferences', Path(__file__).resolve().parents[1] / 'user_prefs.py')
_preferences = module_from_spec(_spec)
_spec.loader.exec_module(_preferences)

posting_text = _preferences._component('posting_text')
from datetime import date
import re
from unicodedata import normalize
from urllib.parse import urlencode

LABEL = 'jobsdato'
PACE, CAP, TIMEOUT = _preferences.TRANSPORT['jobsdato']
ENDPOINT = 'https://jobsdato.com/.well-known/search'
HEADING = re.compile(r'^#{1,6}[ \t]+', re.M)
JOB = re.compile(r'\[(.+)\]\((https://jobsdato\.com/job/([a-z0-9-]+)/?)\)', re.I)


def enabled(settings):
    return True


def company_from_slug(title, slug, languages=()):
    slug = re.sub(r'-[a-f0-9]{8,40}$', '', slug.lower())
    ascii_title = normalize('NFKD', title).encode('ascii', 'ignore').decode().lower()
    role = re.sub(r'[^a-z0-9]+', '-', ascii_title).strip('-')
    separators = tuple(dict.fromkeys((*posting_text.values('slug_separator', languages), '-at-')))
    for separator in separators:
        prefix = role + separator
        if slug.startswith(prefix):
            return slug[len(prefix):].replace('-', ' ').strip()
    for separator in separators:
        if separator in slug:
            return slug.rsplit(separator, 1)[1].replace('-', ' ').strip()
    return ''


def read(fetch, queries, settings, *, day=None, max_age_days=_preferences.REVIEW_AGE, languages=()):
    day = day or date.today()
    terms = dict.fromkeys(' '.join(part for part in (query['words'], query.get('place')) if part)
                         for query in queries)
    seen = set()
    for term in list(terms)[:CAP]:
        markdown = fetch('GET', ENDPOINT + '?' + urlencode({'q': term}), headers={'Accept': 'text/markdown'})
        if isinstance(markdown, bytes):
            markdown = markdown.decode('utf-8-sig', 'replace')
        if not isinstance(markdown, str):
            continue
        for block in HEADING.split(markdown)[1:]:
            heading, _, details = block.partition('\n')
            match = JOB.fullmatch(heading.strip())
            if not match:
                continue
            title, url, slug = match.groups()
            posted = next((posted for line in details.splitlines()
                           if (posted := posting_text.relative_day(line, day, languages, allow_hours=True))), None)
            company = company_from_slug(title, slug, languages)
            if posted and company and url not in seen and (day - posted).days <= max_age_days:
                seen.add(url)
                yield dict(url=url, title=title.strip(), company=company,
                           posted_on=posted.isoformat())
