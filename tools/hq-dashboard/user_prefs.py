"""Resolve portable engine preferences while retaining legacy dispatch defaults."""
from copy import deepcopy
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import unicodedata
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _component(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ISO_COUNTRY_NAMES = _component('iso_country_names').ISO_COUNTRY_NAMES
_sources = _component('source_capabilities')
CAPABILITIES = _sources.CAPABILITIES
STARTER_SOURCES = _sources.STARTER_SOURCES
PLATFORM_NO_READ_HOSTS = _sources.PLATFORM_NO_READ_HOSTS
TRANSPORT = _sources.TRANSPORT
DISCOVERY_BUDGETS = _sources.DISCOVERY_BUDGETS
WORKABLE_BUDGET = _sources.WORKABLE_BUDGET
REVIEW_AGE = 14
LEGACY_AGE = 45
ARCHIVE_AGE = 60
DEFAULT_TIMES = ('06:00', '22:00')
AI_PROVIDERS = ('codex', 'claude')


class DailyClock:
    def __init__(self, daily, legacy_offset=None):
        self.at = daily.get('at', DEFAULT_TIMES[0])
        self.explicit_times = 'times' in daily
        self.times = daily.get('times', list(DEFAULT_TIMES))
        self.catch_up = daily.get('catch_up', 'latest')
        self.zone_name = daily.get('timezone', legacy_offset if legacy_offset is not None else 'local')
        self.zone = None
        if 'timezone' not in daily and legacy_offset is not None:
            try:
                self.zone = datetime.fromisoformat('2000-01-01T00:00:00' + legacy_offset).tzinfo
                if self.zone is None:
                    raise ValueError()
            except (TypeError, ValueError):
                raise ValueError('timezone_offset must be a UTC offset such as -03:00.') from None
        elif self.zone_name != 'local':
            try:
                self.zone = ZoneInfo(self.zone_name)
            except (TypeError, ValueError, ZoneInfoNotFoundError):
                raise ValueError('daily_run.timezone must be local or an IANA timezone.') from None
        if not self.valid_time(self.at):
            raise ValueError('The daily start time must look like 06:00.')
        if (not isinstance(self.times, list) or not all(map(self.valid_time, self.times))
                or len(set(self.times)) != len(self.times)):
            raise ValueError('Choose distinct daily search times in HH:MM format.')
        if self.catch_up != 'latest':
            raise ValueError('daily_run.catch_up must be latest.')

    @staticmethod
    def valid_time(value):
        return isinstance(value, str) and re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', value)

    def current(self, instant=None):
        """Return an aware time in the configured zone. Naive inputs are local wall times."""
        instant = datetime.now(timezone.utc) if instant is None else instant
        if instant.tzinfo is None and self.zone is not None:
            return instant.replace(tzinfo=self.zone)
        return instant.astimezone(self.zone)

    def schedule(self, review):
        return sorted(self.times) if review or self.explicit_times else [self.at]

    def slot(self, now, times):
        wall = now.replace(tzinfo=None)
        candidates = [datetime.combine(wall.date() - timedelta(days=offset), time.fromisoformat(at))
                      for at in times for offset in (0, 1)]
        # On the repeated hour a slot from the first pass stays due after the wall clock rolls back.
        instant = now.astimezone(timezone.utc)
        return max((candidate for candidate in candidates if candidate <= wall or (
            self.zone is not None and now.fold
            and self.current(candidate).astimezone(timezone.utc) <= instant)), default=None)

    def recorded(self, value):
        """Read date-only and naive stamps as wall times and convert aware instants."""
        if not isinstance(value, str):
            return None
        try:
            return self.current(datetime.fromisoformat(value))
        except ValueError:
            return None


def fingerprint(*values):
    return sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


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


_settings = _component('hq_settings')


def ordered_lanes(lanes):
    return [lane for _, lane in sorted(enumerate(lanes),
                                     key=lambda pair: pair[1].get('priority', pair[0]))]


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
        self.clock = DailyClock(self.daily_run, settings.get('timezone_offset'))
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
        if 'lanes' in self.goals:
            self.goals['lanes'] = ordered_lanes(self.goals['lanes'])
        self.goals.setdefault('seniority', {}).setdefault('stretch_gap_years', _settings.DEFAULT_STRETCH_GAP_YEARS)
        self.review.setdefault('rules', [])
        self.recommendations.setdefault('want_weight', _settings.DEFAULT_WANT_WEIGHT)

        self.ai_accounts_resolved = connected_accounts is not None
        self.ai['provider'] = ai_provider(self.ai.get('provider'), connected_accounts)
        if self.daily_run.get('judge_ai') is None:
            self.daily_run['judge_ai'] = self.ai['provider']
        self.daily_run.setdefault('timezone', self.clock.zone_name)
        self.daily_run.setdefault('times', self.clock.times)
        self.daily_run.setdefault('catch_up', self.clock.catch_up)
        self.tracker.setdefault('archive_after_days', ARCHIVE_AGE)
        self.ui.setdefault('language', None)

    def result_fingerprint(self, profile, *, excluded=(), read_hosts=()):
        schedule = self.clock.schedule(bool(self.search.get('review_queue')))
        run_policy = [self.daily_run['timezone'], schedule, self.daily_run['catch_up'],
                      self.daily_run['judge_ai'], self.daily_run.get('judge', 'on'),
                      self.daily_run.get('recheck', 'on')]
        return fingerprint(profile, self.search, self.search_engines, self.work_rules, self.goals, self.review,
                           self.recommendations, run_policy, self.ai, self.no_automatic_read_hosts,
                           self.ui['language'], excluded, read_hosts)

    def country_code(self, value):
        if isinstance(value, str):
            code = value.strip().upper()
            if code in ISO_COUNTRY_NAMES:
                return code
            aliases = self.work_rules['location_aliases']
            alias = next((target for name, target in aliases.items() if place_key(name) == place_key(value)), value)
            return country_code(alias)
        return None

    def effective_sources(self, legacy):
        selected = self.search['sources']
        return tuple(dict.fromkeys(legacy if selected is None else selected))

    @property
    def work_modes(self):
        return {self.mode(mode) or place_key(mode) for mode in self.work_rules['work_modes']}

    @staticmethod
    def mode(value):
        return {
            'on site': 'onsite', 'onsite': 'onsite', 'in office': 'onsite', 'office': 'onsite',
            'hybrid': 'hybrid', 'remote': 'remote', 'telecommute': 'remote', 'telecommuting': 'remote',
        }.get(place_key(value)) if isinstance(value, str) else None

    @property
    def wants_remote_queries(self):
        return 'remote' in self.work_modes or (not self.work_modes and bool(self.work_rules.get('remote_regions')))

    def accepts_mode(self, mode):
        return not mode or not self.work_modes or mode in self.work_modes

    def source_mode_reason(self, name):
        if CAPABILITIES[name].get('remote_only') and not self.accepts_mode('remote'):
            return 'This source only has remote jobs, which your work modes exclude.'
        return ''

    def transport(self, name):
        return TRANSPORT[name]

    def query_places(self):
        rules = self.work_rules
        places = list(self.profile_countries())
        if self.wants_remote_queries:
            places[1:1] = ['Remote']
        if rules.get('relocation_wish'):
            places.append('Abroad with relocation')
        return list(dict.fromkeys(places))

    def profile_countries(self):
        return tuple(filter(None, (self.work_rules.get('home_country'),
                                   *self.work_rules.get('authorized_countries', ()))))

    def market_key(self, place):
        return self.country_code(place) or (
            self.country_code(place.rsplit(',', 1)[-1]) if ',' in place else None) or place_key(place)

    def rotate_queries(self, rows, day, *, turn=None):
        """Visit each market once before using another phrase in that market."""
        groups = defaultdict(list)
        for row in rows:
            groups[self.market_key(row['place'])].append(row)
        priorities = list(dict.fromkeys(map(self.market_key, self.search['market_priority'])))
        ordered = [key for key in priorities if key in groups]
        rest = sorted(key for key in groups if key not in ordered)
        if rest:
            offset = (day.toordinal() if turn is None else turn) % len(rest)
            ordered.extend(rest[offset:] + rest[:offset])
        return [groups[key][index] for index in range(max(map(len, groups.values()), default=0))
                for key in ordered if index < len(groups[key])]

    def source_market(self, name, place):
        """Return the provider code and whether its coverage is unverified."""
        key = self.market_key(place)
        profile_codes = {self.country_code(country) for country in self.profile_countries()}
        options = self.search_engines.get(name, {})
        mapping = options.get('markets' if name == 'adzuna' else 'locales', {})
        explicit = next((value.strip() for label, value in mapping.items()
                         if self.market_key(label) == key), None)
        # A single market the user set by hand ("country" or "locale") is an explicit
        # choice for every place, not a silent fallback, so it is still honoured.
        single = options.get('country' if name == 'adzuna' else 'locale')
        if not explicit and isinstance(single, str) and single.strip():
            explicit = single.strip()
        code = key if key in profile_codes else None
        if name == 'adzuna':
            market = (explicit or code or '').lower()
            return (market if market in CAPABILITIES[name]['markets'] else None), False
        if explicit:
            return (explicit if re.fullmatch(r'[a-z]{2}_[A-Z]{2}', explicit) else None), False
        language = 'es' if code in _sources.SPANISH_LOCALE_COUNTRIES else _sources.LOCALE_LANGUAGE_HINTS.get(code, 'en')
        return (f'{language}_{code}' if code else None), bool(code)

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


def ai_provider(explicit, connected_accounts=()):
    accounts = set(connected_accounts or ()).intersection(AI_PROVIDERS)
    return explicit if explicit is not None else next(iter(accounts)) if len(accounts) == 1 else None


def resolve(profile=None, settings=None, *, root=None, connected_accounts=None):
    """Accept already loaded inputs, or read the profile and settings of a data root."""
    if root is not None:
        if profile is None:
            path = Path(root) / 'profile.json'
            profile = _component('search_profile').load(path) if path.is_file() else {}
        if settings is None:
            settings = _settings.load(root, defaults_root=_settings.app_root(), merge_search_engines=True)
    return UserPrefs(profile or {}, settings or {}, connected_accounts)
