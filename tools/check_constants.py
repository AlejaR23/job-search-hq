"""Find new fixed preferences in the search, tracker and parity Python code."""
import ast
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import tokenize
from typing import NamedTuple
import unicodedata


ROOT = Path(__file__).resolve().parents[1]
ENGINE_DIRS = ('tools/hq-dashboard', 'tools/tracker', 'tools/parity')
ALLOWLIST = {
    'tools/hq-dashboard/user_prefs.py',
    'tools/hq-dashboard/places.py',
    'tools/hq-dashboard/source_capabilities.py',
    'tools/hq-dashboard/posting_text.py',
    'tools/hq-dashboard/iso_country_names.py',
    'tools/hq-dashboard/lead_policy_fixtures.py',
}
BASELINE = Path('tools/check_constants_baseline.tsv')
CATEGORIES = {'day-window', 'country', 'clock-time', 'host', 'model'}

DAY_FIELD = re.compile(r'(?:^|_)(?:days?|posting_age|age_window)(?:_|$)', re.I)
DAY_TEXT = re.compile(r'(?<![\w.])[+-]?\d+(?:\.\d+)?(?:\s+|-)d(?:ays?|ías?)\b', re.I)
CLOCK = re.compile(r'(?<![\d:])(?:[01]\d|2[0-3]):[0-5]\d(?!\d)')
URL_HOST = re.compile(r'https?://(?:[^/\s@]+@)?(\[[0-9a-f:]+\]|[a-z0-9][a-z0-9.-]*)', re.I)
BARE_HOST = re.compile(
    r'(?<![\w-])(?:[a-z0-9-]+\.)+(?:app|biz|cloud|co|com|dev|edu|gov|info|int|io|jobs|me|net|org|site|tech|xyz)'
    r'(?![\w.-])', re.I)
HOST_FIELD = re.compile(r'(?:^|_)(?:hosts?|domains?|origin|(?:base_)?urls?|endpoints?)(?:_|$)', re.I)
HOST_VALUE = re.compile(r'(?:localhost|(?:[a-z0-9-]+\.)+[a-z0-9-]+)(?::\d+)?', re.I)
MODEL = re.compile(
    r'(?<![\w-])(?:gpt-[a-z0-9]|o[134](?=$|[^a-z0-9-]|-[a-z0-9])|'
    r'claude-(?:\d|opus|sonnet|haiku)|gemini-?\d|gemini-(?:pro|flash|ultra)|'
    r'(?:llama|mistral|mixtral|deepseek|qwen|grok|command|nova|phi)[- ]?\d|'
    r'(?:deepseek|gpt-oss|mistral|codestral|ministral|command|nova|grok)-[a-z0-9]|codex-mini)'
    r'[a-z0-9._-]*(?<![._-])(?![\w-])', re.I)
MODEL_FIELD = re.compile(r'(?:^|_)models?(?:_|$)', re.I)
COUNTRY_FIELD = re.compile(r'(?:^|_)(?:countr(?:y|ies)|markets?|locales?|geos?)(?:_|$)', re.I)


class Key(NamedTuple):
    path: str
    category: str
    fingerprint: str


@dataclass(frozen=True)
class Hit:
    key: Key
    line: int
    value: str


def read_ast(path):
    with tokenize.open(path) as source:
        return ast.parse(source.read(), filename=str(path))


def country_key(value):
    return ''.join(char for char in unicodedata.normalize('NFKD', value.casefold())
                   if not unicodedata.combining(char))


def country_patterns(root):
    names_path = root / 'tools/hq-dashboard/iso_country_names.py'
    mapping = next(ast.literal_eval(node.value) for node in read_ast(names_path).body
                   if isinstance(node, ast.Assign) and any(
                       name_of(target) == 'ISO_COUNTRY_NAMES' for target in node.targets))
    # Include localized aliases already recognized by the preference resolver.
    prefs = read_ast(root / 'tools/hq-dashboard/user_prefs.py')
    aliases = set()
    for node in prefs.body:
        if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                and ast.unparse(node.value.func) == 'COUNTRY_CODES.update'):
            aliases.update(ast.literal_eval(node.value.args[0]))
    names = set(mapping.values())
    exact = {country_key(name) for name in names | aliases}
    # Uppercase two-letter tokens in prose are often acronyms. Look for exact
    # values, lists of codes, locales and explicit country fields.
    codes = '|'.join(sorted(mapping))
    code = re.compile(rf'(?:{codes})')
    locales = re.compile(rf'(?<!\w)[a-z]{{2,3}}[-_]({codes})(?!\w)')
    multiword = {name.casefold() for name in names | aliases if ' ' in name}
    phrases = '|'.join(map(re.escape, sorted(multiword, key=lambda word: (-len(word), word))))
    proper = '|'.join(map(re.escape, sorted(name for name in names if ' ' not in name)))
    mentions = re.compile(rf'(?<!\w)((?i:{phrases})|{proper})(?!\w)')
    return exact, code, locales, mentions


def string_hits(value, field, countries):
    exact, code, locales, mentions = countries
    cleaned = value.strip()
    codes = re.split(r'[\s,;|/]+', cleaned)
    if country_key(cleaned) in exact or all(code.fullmatch(part) for part in codes):
        yield 'country', cleaned
    else:
        for match in mentions.finditer(value):
            yield 'country', match[0]
        for match in locales.finditer(value):
            yield 'country', match[1]
        if COUNTRY_FIELD.search(field) and code.fullmatch(cleaned.upper()):
            yield 'country', cleaned
    for pattern, category in ((DAY_TEXT, 'day-window'), (CLOCK, 'clock-time'), (MODEL, 'model')):
        for match in pattern.finditer(value):
            yield category, match[0]
    if MODEL_FIELD.search(field) and re.fullmatch(
            r'(?:opus|sonnet|haiku|[a-z][a-z0-9._-]*\d[a-z0-9._-]*)', cleaned, re.I):
        if not MODEL.search(cleaned):
            yield 'model', cleaned
    host_text = value.replace(r'\.', '.').replace(r'\b', ' ')
    hosts = {hit[1].lower().rstrip('.') for hit in URL_HOST.finditer(host_text)}
    hosts.update(hit[0].lower() for hit in BARE_HOST.finditer(host_text))
    if HOST_FIELD.search(field) and HOST_VALUE.fullmatch(cleaned):
        hosts.add(cleaned.split(':')[0].lower())
    for host in sorted(hosts):
        yield 'host', host


def name_of(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return name_of(node.slice)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ''


def field_of(node, parents):
    for parent in parents:
        if isinstance(parent, ast.keyword):
            return parent.arg or ''
        if isinstance(parent, ast.Assign):
            return ' '.join(map(name_of, parent.targets))
        if isinstance(parent, (ast.AnnAssign, ast.NamedExpr, ast.AugAssign)):
            return name_of(parent.target)
        if isinstance(parent, ast.Dict):
            return next((name_of(key) for key, value in zip(parent.keys, parent.values) if node is value), '')
        if isinstance(parent, ast.arguments):
            args = [*parent.posonlyargs, *parent.args]
            return next((arg.arg for arg, value in [*zip(args[len(args) - len(parent.defaults):], parent.defaults),
                                                    *zip(parent.kwonlyargs, parent.kw_defaults)]
                         if node is value), '')
        if isinstance(parent, ast.Call):
            function = name_of(parent.func)
            if node in parent.args:
                if node is parent.args[0] and function == 'timedelta':
                    return 'days'
                if len(parent.args) == 2 and node is parent.args[1] and function in ('get', 'setdefault'):
                    return name_of(parent.args[0])
            if function not in ('abs', 'float', 'int', 'max', 'min', 'round'):
                return ''
        if isinstance(parent, ast.Compare):
            return ' '.join(name_of(value) for value in [parent.left, *parent.comparators] if value is not node)
        if isinstance(parent, ast.stmt):
            return ''
        node = parent
    return ''


def scan(root=ROOT):
    countries = country_patterns(root)
    for folder in ENGINE_DIRS:
        for path in sorted((root / folder).rglob('*.py')):
            relative = path.relative_to(root).as_posix()
            parts = path.relative_to(root / folder).parts
            if relative in ALLOWLIST or path.stem.startswith(('test_', 'conftest')) or any(
                    part in {'tests', 'docs', 'data'} for part in parts[:-1]):
                continue
            tree = read_ast(path)
            parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
            for node in ast.walk(tree):
                if not isinstance(node, ast.Constant):
                    continue
                ancestors = []
                parent = parents.get(node)
                while parent is not None:
                    ancestors.append(parent)
                    parent = parents.get(parent)
                field = field_of(node, ancestors)
                value = node.value
                if isinstance(value, (str, bytes)):
                    if isinstance(value, bytes):
                        value = value.decode('utf-8', errors='replace')
                    literals = string_hits(value, field, countries)
                elif type(value) in (int, float) and any(DAY_FIELD.search(part) for part in field.split()):
                    literals = [('day-window', str(value))]
                else:
                    continue
                # Use syntax rather than line numbers so unrelated edits do not
                # invalidate known hits. The scanner still counts duplicates.
                anchor = next((part for part in ancestors if isinstance(part, ast.stmt)), node)
                syntax = ast.dump(anchor, include_attributes=False) if not isinstance(
                    anchor, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else anchor.name
                for category, literal in literals:
                    digest = sha256(f'{syntax}\0{field}\0{literal}'.encode('utf-8')).hexdigest()[:24]
                    # Groups of three keep long digit runs out of the baseline text.
                    digest = '-'.join(digest[i:i + 3] for i in range(0, 24, 3))
                    yield Hit(Key(relative, category, digest), node.lineno, literal)


def read_baseline(path):
    known = Counter()
    for line_number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), start=1):
        if not line.strip() or line.startswith('#'):
            continue
        try:
            filename, category, reason, fingerprints = line.split('\t', 3)
            keys = Counter(Key(filename, category, digest) for digest in fingerprints.split())
            if (not keys or known.keys() & keys.keys() or category not in CATEGORIES or not reason.strip()
                    or any(not re.fullmatch(r'(?:[0-9a-f]{3}-){7}[0-9a-f]{3}', key.fingerprint) for key in keys)):
                raise ValueError()
            known.update(keys)
        except ValueError:
            raise ValueError(f'{path.name}:{line_number}: invalid baseline entry.') from None
    return known


def main():
    try:
        known = read_baseline(ROOT / BASELINE)
        hits = sorted(scan(), key=lambda hit: (hit.key.path, hit.line, hit.key.category, hit.value))
    except (OSError, SyntaxError, ValueError, StopIteration) as error:
        print(error)
        return 1
    new = []
    for hit in hits:
        if known[hit.key]:
            known[hit.key] -= 1
        else:
            new.append(hit)
    for hit in new:
        print(f'{hit.key.path}:{hit.line}: new {hit.key.category} literal {hit.value!r}')
    if new:
        print('Resolve new fixed preferences through user preferences or the relevant data module.')
        return 1
    print(f'Checked engine constants. {len(hits)} reviewed existing hits and no new hits.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
