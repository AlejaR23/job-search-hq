"""Shared job dates, age, scan window and exact duplicate keys."""
from datetime import date, datetime
import importlib.util
from pathlib import Path
import re
import unicodedata

_stage_spec = importlib.util.spec_from_file_location('tracker_freshness_stages', Path(__file__).with_name('stages.py'))
stages = importlib.util.module_from_spec(_stage_spec)
_stage_spec.loader.exec_module(stages)

_prefs_spec = importlib.util.spec_from_file_location(
    'tracker_user_prefs', Path(__file__).resolve().parent.with_name('hq-dashboard') / 'user_prefs.py')
preferences = importlib.util.module_from_spec(_prefs_spec)
_prefs_spec.loader.exec_module(preferences)

WINDOW_DAYS = preferences.LEGACY_AGE
ARCHIVE_DAYS = preferences.ARCHIVE_AGE


def data_root():
    return preferences._component('hq_settings').data_root()
_rejected = next(s['name'] for s in stages.STAGES if s['id'] == 'rejected')
KEEP_STAGES = tuple(name for name in stages.NAMES
                    if name in stages.DATA['rejected_from'] or name == _rejected)
ARCHIVE_STAGES = tuple(name for name in stages.NAMES if name not in KEEP_STAGES)
SOURCES = ('greenhouse', 'lever', 'ashby', 'linkedin', 'page', 'first_seen')


def sheet_date(name):
    if isinstance(name, datetime):
        return name.date().isoformat()
    if isinstance(name, date):
        return name.isoformat()
    match = re.search(r'\d{4}-\d{2}-\d{2}', str(name or ''))
    if match:
        try:
            return date.fromisoformat(match.group()).isoformat()
        except ValueError:
            pass
    return None


def parse_posted(value):
    posted = sheet_date(value)
    if posted is None:
        return None, 'first_seen'
    text = str(value or '')
    for source, pattern in (('greenhouse', r'\b(?:greenhouse|gh)\b'),
                            ('lever', r'\blever\b'), ('ashby', r'\bashby\b'),
                            ('linkedin', r'\blinkedin\b')):
        if re.search(pattern, text, re.I):
            return posted, source
    return posted, 'page'


def is_about(source, text):
    return source in ('linkedin', 'ashby', 'first_seen') or bool(
        re.match(r'about\b', str(text or '').strip(), re.I))


def age_date(posted_on, first_seen, *, prefs=None, date_source=None):
    prefs = prefs or preferences.resolve()
    posted, seen = sheet_date(posted_on), sheet_date(first_seen)
    if prefs.posting_date_first and date_source == 'first_seen':
        posted = None
    return prefs.age_date(posted, seen)


def age_days(posted_on, first_seen, today=None, *, prefs=None, date_source=None):
    basis = age_date(posted_on, first_seen, prefs=prefs, date_source=date_source)
    return ((today or date.today()) - date.fromisoformat(basis)).days if basis else None


def job_key(company, role, place):
    def clean(value):
        text = unicodedata.normalize('NFKC', str(value or '')).casefold()
        return ' '.join(''.join(c if c.isalpha() or c.isdigit() else ' ' for c in text).split())
    key = tuple(clean(value) for value in (company, role, place))
    return key if key[0] and key[1] else None


def in_window(age, *, prefs=None):
    return age is None or age <= (prefs or preferences.resolve()).posting_age_days('landing')


def recheck(stage, age):
    return stage in stages.DATA['rejected_from'] or in_window(age)
