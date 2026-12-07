"""Country and region facts from structured fields and place labels."""
import importlib.util
from pathlib import Path
import re


_spec = importlib.util.spec_from_file_location('place_preferences', Path(__file__).with_name('user_prefs.py'))
preferences = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(preferences)
key = preferences.place_key

SUBDIVISIONS = frozenset((
    'AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC '
    'ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC '
    'AB BC MB NB NL NS NT NU ON PE QC SK YT').split())

# A collision needs a positive clue. Unlisted cities remain ambiguous.
CITY_COUNTRIES = {
    'bogota': 'CO', 'medellin': 'CO', 'cali': 'CO', 'cartagena': 'CO',
    'berlin': 'DE', 'hamburg': 'DE', 'munich': 'DE', 'frankfurt': 'DE',
    'delhi': 'IN', 'new delhi': 'IN', 'mumbai': 'IN', 'bengaluru': 'IN', 'bangalore': 'IN',
    'lima': 'PE', 'cusco': 'PE', 'arequipa': 'PE',
    'panama city': 'PA', 'ciudad de panama': 'PA',
    'toronto': 'CA', 'vancouver': 'CA', 'montreal': 'CA', 'ottawa': 'CA',
    'buenos aires': 'AR', 'sydney': 'AU', 'vienna': 'AT', 'brussels': 'BE',
    'tbilisi': 'GE', 'tbilissi': 'GE', 'amsterdam': 'NL',
}
REGIONS = {
    'latam': ('latin america', 'latin american', 'america latina', 'latinoamerica', 'latino america'),
    'emea': ('europe middle east and africa', 'europe middle east africa',
             'europa oriente medio y africa', 'europa medio oriente y africa'),
    'apac': ('asia pacific', 'asia pacifico'),
    'americas': ('the americas', 'las americas'),
    'north america': ('america del norte', 'norteamerica'),
    'south america': ('america del sur', 'sudamerica', 'suramerica'),
    'central america': ('america central', 'centroamerica'),
    'europe': ('europa',),
    'worldwide': ('global', 'anywhere', 'todo el mundo', 'mundial', 'desde cualquier lugar'),
}
REGION_NAMES = {alias: region for region, aliases in REGIONS.items() for alias in (region, *aliases)}
COUNTRY_NAMES = frozenset(preferences.COUNTRY_CODES)


def from_alias(value, aliases):
    label = key(value)
    return next((target for name, target in aliases.items() if key(name) == label), value)


def country(value, aliases=None):
    code = value.strip().upper()
    if code in preferences.ISO_COUNTRY_NAMES:
        return code
    return preferences.country_code(from_alias(value, aliases or {}))


def region(value, aliases=None):
    label = key(from_alias(value, aliases or {}))
    return REGION_NAMES.get(label, label)


def includes(text, phrase):
    return bool(phrase) and f' {phrase} ' in f' {text} '


def named_countries(text, aliases=None):
    """Find complete country names, preferring the longest overlapping name."""
    remaining = key(text)
    matched = set()
    aliases = aliases or {}
    names = {key(alias): country(target) for alias, target in aliases.items()}
    for name in sorted(names.keys() | COUNTRY_NAMES, key=lambda name: (-len(name), name)):
        if includes(remaining, name):
            code = names.get(name, preferences.COUNTRY_CODES.get(name))
            if code:
                matched.add(code)
                remaining = re.sub(rf'(?<!\w){re.escape(name)}(?!\w)', ' ', remaining)
    return matched


def location_countries(text, aliases=None, *, sourced=False):
    names = named_countries(text, aliases)
    if names:
        return names
    parts = text.rsplit(',', 1)
    suffix = parts[-1].strip()
    if not re.fullmatch(r'[a-zA-Z]{2}' if sourced else r'[A-Z]{2}', suffix):
        return set()
    code = suffix.upper()
    if code not in preferences.ISO_COUNTRY_NAMES:
        return set()
    if code in SUBDIVISIONS and (
            not sourced or len(parts) == 1 or CITY_COUNTRIES.get(key(parts[0])) != code):
        return set()
    return {code}


def matches_region(text, wanted, aliases=None):
    folded = key(text)
    canonical = region(wanted, aliases)
    names = (canonical, *REGIONS.get(canonical, ()))
    aliases = aliases or {}
    custom = (key(alias) for alias, value in aliases.items() if region(value) == canonical)
    return any(includes(folded, phrase) for phrase in (*names, *custom))
