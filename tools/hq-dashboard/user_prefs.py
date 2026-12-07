"""Resolve portable engine preferences while retaining legacy dispatch defaults."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import re
import unicodedata


def _component(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ISO_COUNTRY_NAMES = _component('iso_country_names').ISO_COUNTRY_NAMES
REVIEW_AGE = 14
LEGACY_AGE = 45
ARCHIVE_AGE = 60
DEFAULT_TIMES = ('06:00', '22:00')
AI_PROVIDERS = ('codex', 'claude')


def place_key(value):
    plain = unicodedata.normalize('NFKD', value.casefold())
    return ' '.join(re.findall(r'[^\W_]+', ''.join(c for c in plain if not unicodedata.combining(c))))


COUNTRY_CODES = {place_key(name): code for code, name in ISO_COUNTRY_NAMES.items()}
COUNTRY_CODES.update({
    'alemania': 'DE', 'espana': 'ES', 'estados unidos': 'US', 'reino unido': 'GB',
    'brasil': 'BR', 'francia': 'FR', 'paises bajos': 'NL', 'suiza': 'CH',
    'corea del sur': 'KR', 'japon': 'JP', 'republica checa': 'CZ',
    'arabia saudita': 'SA', 'austria': 'AT', 'belgica': 'BE', 'cabo verde': 'CV',
    'ciudad del vaticano': 'VA', 'corea del norte': 'KP', 'dinamarca': 'DK',
    'egipto': 'EG', 'emiratos arabes unidos': 'AE', 'eslovaquia': 'SK',
    'eslovenia': 'SI', 'filipinas': 'PH', 'finlandia': 'FI', 'grecia': 'GR',
    'guinea ecuatorial': 'GQ', 'hungria': 'HU', 'india': 'IN', 'irlanda': 'IE',
    'islandia': 'IS', 'italia': 'IT', 'letonia': 'LV', 'lituania': 'LT',
    'marruecos': 'MA', 'noruega': 'NO', 'nueva zelanda': 'NZ', 'polonia': 'PL',
    'republica dominicana': 'DO', 'rumania': 'RO', 'rusia': 'RU',
    'sudafrica': 'ZA', 'suecia': 'SE', 'tailandia': 'TH', 'turquia': 'TR',
    'ucrania': 'UA', 'united kingdom': 'GB', 'uk': 'GB',
    'united states of america': 'US', 'usa': 'US', 'ee uu': 'US',
})


def country_code(value):
    if not isinstance(value, str):
        return None
    code = value.strip().upper()
    return code if code in ISO_COUNTRY_NAMES else COUNTRY_CODES.get(place_key(value))


def merge_engines(defaults, overrides):
    """Merge nested objects. Lists and scalars are replaced atomically."""
    merged = deepcopy(defaults)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_engines(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


class UserPrefs:
    def __init__(self, profile, settings, connected_accounts):
        self.search = deepcopy(profile.get('search', {}))
        self.work_rules = deepcopy(profile.get('work_rules', {}))
        self.goals = deepcopy(profile.get('goals', {}))
        self.review = deepcopy(profile.get('review', {}))
        self.recommendations = deepcopy(profile.get('recommendations', {}))
        self.search_engines = deepcopy(settings.get('search_engines', {}))
        for name in ('adzuna', 'careerjet'):
            self.search_engines.setdefault(name, {})
        for engine in self.search_engines.values():
            engine.setdefault('markets', {})
            engine.setdefault('locales', {})
        self.daily_run = deepcopy(settings.get('daily_run', {}))
        self.ai = deepcopy(settings.get('ai', {}))
        self.tracker = deepcopy(settings.get('tracker', {}))
        self.ui = deepcopy(settings.get('ui', {}))
        self.no_automatic_read_hosts = list(settings.get('no_automatic_read_hosts', []))

        self._age = self.search.get('max_posting_age_days', self.search.get('landing_max_age_days'))
        self.search['max_posting_age_days'] = self.posting_age_days('review')
        for key, value in (
            ('allow_undated_leads', True), ('sources', None), ('market_priority', []),
            ('posting_languages', []), ('lead_hosts', []), ('feedback_window_days', 60),
            ('date_basis', 'earliest'),
        ):
            self.search.setdefault(key, value)

        rules = self.work_rules
        for key, value in (('work_modes', []), ('location_aliases', {}), ('languages', [])):
            rules.setdefault(key, value)
        rules['home_country_code'] = self.country_code(rules.get('home_country'))
        rules['authorized_country_codes'] = list(dict.fromkeys(
            code for name in rules.get('authorized_countries', []) if (code := self.country_code(name))))
        for index, lane in enumerate(self.goals.get('lanes', [])):
            lane.setdefault('priority', index)
        self.goals.setdefault('seniority', {}).setdefault('stretch_gap_years', 2)
        self.review.setdefault('rules', [])
        self.recommendations.setdefault('want_weight', 0)

        accounts = set(connected_accounts).intersection(AI_PROVIDERS)
        self.ai['provider'] = self.ai.get('provider') or (next(iter(accounts)) if len(accounts) == 1 else None)
        if self.daily_run.get('judge_ai') is None:
            self.daily_run['judge_ai'] = self.ai['provider']
        self.daily_run.setdefault('timezone', 'local')
        self.daily_run.setdefault('times', list(DEFAULT_TIMES))
        self.daily_run.setdefault('catch_up', 'latest')
        self.tracker.setdefault('archive_after_days', ARCHIVE_AGE)
        self.ui.setdefault('language', None)

    def country_code(self, value):
        if isinstance(value, str):
            code = value.strip().upper()
            if code in ISO_COUNTRY_NAMES:
                return code
            aliases = self.work_rules['location_aliases']
            alias = next((target for name, target in aliases.items() if place_key(name) == place_key(value)), value)
            return country_code(alias)
        return None

    @property
    def posting_date_first(self):
        return self.search['date_basis'] == 'posting_date'

    def age_date(self, posted, *history):
        if posted and self.posting_date_first:
            return posted
        return min((day for day in (posted, *history) if day), default=None)

    def posting_age_days(self, path):
        return self._age if self._age is not None else {
            'review': REVIEW_AGE, 'legacy': LEGACY_AGE, 'landing': LEGACY_AGE,
        }[path]


def resolve(profile=None, settings=None, *, root=None, connected_accounts=()):
    """Accept already loaded inputs, or read the profile and settings of a data root."""
    if root is not None:
        config = _component('hq_settings')
        if profile is None:
            path = Path(root) / 'profile.json'
            profile = _component('search_profile').load(path) if path.is_file() else {}
        if settings is None:
            settings = config.load(root, defaults_root=config.app_root(), merge_search_engines=True)
    return UserPrefs(profile or {}, settings or {}, connected_accounts)
