"""Record, replay and compare both scheduled search paths on disposable data."""
import argparse
from base64 import b64decode, b64encode
from collections import defaultdict, deque
from contextlib import ExitStack, closing
from datetime import date, datetime, timezone
from difflib import unified_diff
from email.message import Message
import http.client
import importlib.util
from io import BytesIO
from itertools import count
import json
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit
from uuid import NAMESPACE_URL, uuid5


APP = Path(__file__).resolve().parents[2]
PRIVATE_NAMES = {'.aws', '.codex', '.git', '.ssh', '.venv', 'agent-auth', 'search-keys.json', '__pycache__'}
RESPONSE_HEADERS = {'location', 'content-type', 'content-length', 'retry-after', 'cf-mitigated'}
SECRET_FIELDS = {'key', 'api_key', 'app_key', 'app_id', 'access_token', 'refresh_token', 'password'}
ERRORS = {kind.__name__: kind for kind in (OSError, TimeoutError, ConnectionError, http.client.HTTPException)}


class MissingRecording(BaseException):
    """The engine's normal provider error handling must not swallow a fixture miss."""


def encoded(value):
    return b64encode(value).decode('ascii')


def json_text(value):
    return json.dumps(value, indent=2, ensure_ascii=False, default=lambda raw: {'base64': encoded(raw)}) + '\n'


def read_json(path):
    return Path(path).read_text(encoding='utf-8')


class Recorder:
    def __init__(self, fixture=None):
        self.replaying = fixture is not None
        self.events = []
        self.responses = defaultdict(deque)
        self.last = {}
        for event in fixture or []:
            key = self.key(event['kind'], event['input'])
            self.responses[key].append(event['output'])
            self.last[key] = event['output']

    @staticmethod
    def key(kind, request):
        return kind, json.dumps(request, sort_keys=True, ensure_ascii=False)

    def begin(self, kind, request):
        event = {'kind': kind, 'input': request, 'output': None}
        self.events.append(event)
        if self.replaying:
            key = self.key(kind, request)
            answers = self.responses[key]
            if not answers and key in self.last:
                # A retry the recording never reached (replay waits less than live time did):
                # serve the same answer again and mark it, so compare shows it.
                event['repeated'] = True
                answers.append(self.last[key])
            if not answers and os.environ.get('PARITY_LENIENT') and kind == 'http':
                # Lenient replay: answer unrecorded requests the same way in every run, so two
                # code versions replayed at the same speed can be compared fairly.
                event['unrecorded'] = True
                answers.append({'status': 503, 'reason': 'Not recorded', 'headers': [], 'chunks': []})
            if not answers:
                raise MissingRecording(f'Unrecorded {kind} at event {len(self.events)}: {request.get("url", "prompt or lookup")}'
                                       f' {str(request.get("body") or "")[:300]}')
            event['output'] = answers.popleft()
        return event

    def call(self, kind, request, invoke, expected_errors=()):
        event = self.begin(kind, request)
        if self.replaying:
            output = event['output']
            if 'error' in output:
                classes = {cls.__name__: cls for cls in expected_errors}
                raise classes[output['error']](output['message'])
            return output['answer']
        try:
            answer = invoke()
        except expected_errors as exc:
            kind = next(cls.__name__ for cls in expected_errors if isinstance(exc, cls))
            event['output'] = {'error': kind, 'message': str(exc)}
            raise
        event['output'] = {'answer': answer}
        return answer


def request_fields(conn, method, target, body, headers):
    host = next((value for name, value in headers.items() if name.lower() == 'host'), conn.host)
    scheme = 'https' if isinstance(conn, http.client.HTTPSConnection) else 'http'
    if host == conn.host and conn.port != conn.default_port:
        host += f':{conn.port}'
    url = target if target.startswith(('http://', 'https://')) else f'{scheme}://{host}{target}'
    parts = urlsplit(url)
    if (parts.username or parts.password or any(name.lower() in SECRET_FIELDS for name, _ in parse_qsl(parts.query))
            or any(name.lower() in ('authorization', 'proxy-authorization', 'cookie', 'x-api-key')
                   for name in headers)
            or (parts.hostname or '').endswith('jooble.org') and parts.path.startswith('/api/')):
        raise MissingRecording('The parity recorder requires credential-free HTTP fixtures.')
    if body is not None:
        body = body.decode('utf-8') if isinstance(body, bytes) else body
        try:
            value = json.loads(body)
        except ValueError:
            value = dict(parse_qsl(body))
        if isinstance(value, dict) and SECRET_FIELDS.intersection(value):
            raise MissingRecording('A request body contains a credential field.')
    return dict(method=method, url=url, body=body)


class CapturedResponse:
    """Tap bytes consumed by the real client, preserving streaming and read limits."""
    def __init__(self, response, data):
        self.response, self.data = response, data

    def __getattr__(self, name):
        return getattr(self.response, name)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self.response.close()

    def capture(self, method, *args):
        try:
            chunk = getattr(self.response, method)(*args)
        except (OSError, http.client.HTTPException):
            self.data['read_error'] = True
            raise
        if chunk:
            self.data['chunks'].append(encoded(chunk))
        return chunk

    def read(self, size=-1):
        return self.capture('read', size)

    def read1(self, size=-1):
        return self.capture('read1', size)

    def readline(self, size=-1):
        return self.capture('readline', size)


class RecordedResponse(BytesIO):
    def __init__(self, data):
        super().__init__(b''.join(b64decode(chunk) for chunk in data['chunks']))
        self.status = self.code = data['status']
        self.reason = data['reason']
        self.headers = Message()
        for name, value in data['headers']:
            self.headers[name] = value
        self.msg = self.headers
        self.read_error = data.get('read_error')

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def info(self):
        return self.headers

    def geturl(self):
        return self.url

    def getcode(self):
        return self.code

    def read(self, size=-1):
        chunk = super().read(size)
        if not chunk and self.read_error:
            raise OSError('Recorded response read failure')
        return chunk

    read1 = read


def install_http(stack, recorder, backend):
    original_request = http.client.HTTPConnection.request
    original_response = http.client.HTTPConnection.getresponse

    def request(conn, method, target, body=None, headers=None, *, encode_chunked=False):
        headers = headers or {}
        fields = request_fields(conn, method, target, body, headers)
        event = recorder.begin('http', fields)
        conn.parity_event = event
        if recorder.replaying or backend is not None:
            return
        try:
            original_request(conn, method, target, body, headers, encode_chunked=encode_chunked)
        except (OSError, http.client.HTTPException) as exc:
            event['output'] = {'error': error_type(exc)}
            raise

    def response(conn):
        event = conn.parity_event
        if recorder.replaying:
            result = event['output']
            if 'error' in result:
                raise ERRORS[result['error']]('Recorded HTTP transport failure')
            return RecordedResponse(result)
        if backend is not None:
            status, headers, body = backend(**event['input'])
            result = dict(status=status, reason='', headers=list(headers.items()), chunks=[encoded(body)])
            event['output'] = result
            return RecordedResponse(result)
        try:
            actual = original_response(conn)
        except (OSError, http.client.HTTPException) as exc:
            event['output'] = {'error': error_type(exc)}
            raise
        result = dict(status=actual.status, reason=actual.reason,
                      headers=[(name, value) for name, value in actual.getheaders()
                               if name.lower() in RESPONSE_HEADERS], chunks=[])
        event['output'] = result
        return CapturedResponse(actual, result)

    stack.enter_context(patch.object(http.client.HTTPConnection, 'request', request))
    stack.enter_context(patch.object(http.client.HTTPConnection, 'getresponse', response))


def error_type(exc):
    return next(name for name, cls in reversed(ERRORS.items()) if isinstance(exc, cls))


class FrozenRunClock:
    """The time module, except that monotonic() stays at the run's start."""

    def __init__(self, start):
        self.start = start

    def monotonic(self):
        return self.start

    def __getattr__(self, name):
        return getattr(time, name)


def install_clock(stack, day_time):
    class FrozenDate(date):
        @classmethod
        def today(cls):
            return cls.fromordinal(day_time.date().toordinal())

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            stamp = day_time if tz is None else day_time.astimezone(tz)
            return cls.fromisoformat(stamp.isoformat())

        @classmethod
        def utcnow(cls):
            return cls.now(timezone.utc).replace(tzinfo=None)

    stack.enter_context(patch('datetime.date', FrozenDate))
    stack.enter_context(patch('datetime.datetime', FrozenDatetime))
    stack.enter_context(patch.object(time, 'time', day_time.timestamp))


def copy_root(source, target):
    def ignore(folder, names):
        parent = Path(folder)
        return [name for name in names if name.casefold() in PRIVATE_NAMES or name.casefold().startswith('.env')
                or (parent / name).is_symlink()
                or getattr((parent / name).lstat(), 'st_file_attributes', 0) & 0x400]

    shutil.copytree(source, target, ignore=ignore)
    work = target / 'work'
    work.mkdir(exist_ok=True)
    for name in ('daily-runs.sqlite3', 'ai-usage.sqlite3'):
        for suffix in ('', '-wal', '-shm', '-journal'):
            (work / (name + suffix)).unlink(missing_ok=True)
    snapshots = work / 'daily-runs'
    if snapshots.is_dir() and snapshots.resolve().is_relative_to(target.resolve()):
        shutil.rmtree(snapshots)
    backlog = work / 'search-backlog.sqlite3'
    if backlog.is_file():
        with closing(sqlite3.connect(backlog)) as db, db:
            db.execute('DROP TABLE IF EXISTS review_plans')


def load_daily():
    spec = importlib.util.spec_from_file_location('parity_daily', APP / 'tools' / 'tracker' / 'daily_run.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def table_rows(path):
    if not path.is_file():
        return {}
    tables = {}
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        names = db.execute("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
        for (name,) in names:
            identifier = '"' + name.replace('"', '""') + '"'
            keys = sorted((row['pk'], row['name']) for row in db.execute(f'PRAGMA table_info({identifier})') if row['pk'])
            rows = db.execute(f'SELECT * FROM {identifier}' if keys else f'SELECT rowid AS parity_rowid, * FROM {identifier}')
            tables[name] = {tuple(row[column] for _, column in keys) if keys else (row['parity_rowid'],):
                            dict(row) for row in rows}
    return tables


def tracker_diff(before, after):
    result = []
    for table in sorted(before.keys() | after.keys()):
        old, new = before.get(table, {}), after.get(table, {})
        for key in sorted(old.keys() | new.keys(), key=repr):
            if old.get(key) != new.get(key):
                change = 'added' if key not in old else 'removed' if key not in new else 'changed'
                result.append(dict(table=table, key=list(key), change=change, before=old.get(key), after=new.get(key)))
    return result


def result_row(job, status, reason=''):
    return dict(company=job['company'], title=job['title'], link=job['link'], status=status, reason=reason)


def ordered_rows(daily, profile, work, stamp, outcome, snapshot, review):
    if not review:
        return [result_row(job, 'landing', job.get('place_sentence', '')) for job in snapshot['landing']]
    backlog = work / 'search-backlog.sqlite3'
    visible = daily.ai_shadow.review(backlog, profile['id'], stamp.date(), profile)
    rows = [result_row(job, 'review', job.get('fit_reason', '')) for job in visible['jobs']]
    with closing(sqlite3.connect(backlog)) as db:
        rows.extend(result_row(json.loads(body), 'hidden', reason) for body, reason in db.execute(
            'SELECT body,reason FROM review_hidden WHERE profile_id=? AND run_id=? ORDER BY rowid',
            (profile['id'], outcome['run_id'])))
    return rows


class FixtureSocket:
    def __getattr__(self, name):
        if name in ('settimeout', 'shutdown', 'close'):
            return lambda *args: None
        raise AttributeError(name)


def install_link_reads(stack, module, recorder, mocked):
    resolve = module.public_address
    render = module.browser_reader

    def resolve_recorded(host, deadline=None):
        return recorder.call('dns', {'host': host}, lambda: '8.8.8.8' if mocked else resolve(host, deadline))

    def render_recorded(url, timeout):
        result = recorder.call('browser', {'url': url}, lambda: None if mocked else render(url, timeout))
        return tuple(result) if result is not None else None

    stack.enter_context(patch.object(module, 'public_address', resolve_recorded))
    stack.enter_context(patch.object(module, 'browser_reader', render_recorded))
    if mocked or recorder.replaying:
        stack.enter_context(patch.object(module, 'socket', SimpleNamespace(create_connection=lambda *a, **k: FixtureSocket())))
        stack.enter_context(patch.object(module, 'ssl', SimpleNamespace(
            create_default_context=lambda: SimpleNamespace(wrap_socket=lambda sock, **k: sock),
            SSLError=module.ssl.SSLError)))


def run_path(source, root, stamp, review, recorder, profile_path, http, complete):
    copy_root(source, root)
    path = root / 'profile.json'
    profile = json.loads(read_json(profile_path or path))
    profile['search']['review_queue'] = review
    profile['search']['ai_shadow'] = review
    path.write_text(json_text(profile), encoding='utf-8')
    settings = root / 'settings.json'
    options = json.loads(read_json(settings)) if settings.exists() else {}
    options.setdefault('daily_run', {}).update(before=[], copies=[])
    settings.write_text(json_text(options), encoding='utf-8')
    work = root / 'work'
    tracker = work / 'applications-tracker.sqlite3'
    before = table_rows(tracker)
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {'JOB_SEARCH_HQ_DATA': str(root)}))
        install_clock(stack, stamp)
        install_http(stack, recorder, http)
        identifiers = count()
        stack.enter_context(patch('uuid.uuid4', lambda: uuid5(
            NAMESPACE_URL, f'job-search-hq-parity/{profile["id"]}/{stamp}/{review}/{next(identifiers)}')))
        daily = load_daily()
        # The run stamps rows with start time plus elapsed seconds; hold elapsed at zero
        # so a slow machine can't move a stamp to the next second between record and replay.
        stack.enter_context(patch.object(daily, 'clock', FrozenRunClock(time.monotonic())))
        for links in (daily.link_fetch, daily.recheck.posting_reader(), daily.ai_shadow.engines.links):
            install_link_reads(stack, links, recorder, http is not None)
        checked = daily.daily_search.profiles.load(path)
        provider = daily.configuration(root)['judge_ai']
        seam = daily.judge.seam
        fallback = complete or (lambda prompt, schema: seam.complete(prompt, schema, engine=provider))

        def ask(prompt, schema):
            normalized = prompt.replace(str(root), '<data-root>').replace(str(APP), '<app-root>')
            return recorder.call('ai', {'prompt': normalized, 'schema': schema},
                                 lambda: fallback(prompt, schema), (seam.AiBadAnswer, seam.AiUnavailable))

        outcome = daily.run_daily(root, stamp, trigger='manual', complete=ask)
        snapshot_path = work / 'daily-runs' / (outcome['run_id'] + '.json')
        if not snapshot_path.is_file():
            raise RuntimeError(f'{"Review" if review else "Legacy"} search did not produce a new snapshot: {outcome["phases"]}')
        snapshot = json.loads(read_json(snapshot_path))
        rows = ordered_rows(daily, checked, work, stamp, outcome, snapshot, review)
    return dict(requests=[event['input'] for event in recorder.events if event['kind'] == 'http'],
                ai_prompts=[event['input']['prompt'] for event in recorder.events if event['kind'] == 'ai'],
                results=rows, tracker_effects=tracker_diff(before, table_rows(tracker)),
                phases=outcome['phases'], counts=snapshot['metadata'].get('counts', {}))


def exercise(root, stamp, *, fixtures=None, profiles=None, http=None, complete=None):
    traces, recordings = {}, {}
    stamp = stamp.replace(tzinfo=None)
    with TemporaryDirectory(prefix='job-hq-parity-') as temp:
        # PARITY_RUNNERS=legacy (or review) checks one runner on its own.
        chosen = [name for name in os.environ.get('PARITY_RUNNERS', 'legacy,review').split(',') if name]
        for name in ('legacy', 'review'):
            if name not in chosen:
                continue
            recorder = Recorder(fixtures[name] if fixtures is not None else None)
            traces[name] = run_path(Path(root), Path(temp) / name, stamp, name == 'review', recorder,
                                    (profiles or {}).get(name), http, complete)
            recordings[name] = recorder.events
    return traces, recordings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    for action in ('record', 'replay'):
        sub = commands.add_parser(action)
        sub.add_argument('--data-root', type=Path, required=True)
        sub.add_argument('--at', type=datetime.fromisoformat, required=True, help='Local date and time in ISO format')
        sub.add_argument('--fixtures', type=Path, required=True)
        sub.add_argument('--trace', type=Path, required=True)
        for name in ('legacy', 'review'):
            sub.add_argument(f'--{name}-profile', type=Path)
    compare = commands.add_parser('compare')
    compare.add_argument('before', type=Path)
    compare.add_argument('after', type=Path)
    opts = parser.parse_args(argv)
    if opts.action == 'compare':
        before, after = (json_text(json.loads(read_json(path))).splitlines(keepends=True)
                         for path in (opts.before, opts.after))
        delta = list(unified_diff(before, after, fromfile='before', tofile='after'))
        print(''.join(delta) if delta else 'Traces match.', end='\n')
        return int(bool(delta))
    if opts.at.tzinfo is not None:
        parser.error('--at takes a local date and time without an offset.')
    fixtures = json.loads(read_json(opts.fixtures)) if opts.action == 'replay' else None
    try:
        trace, recorded = exercise(opts.data_root, opts.at, fixtures=fixtures,
                                   profiles={'legacy': opts.legacy_profile, 'review': opts.review_profile})
    except MissingRecording as exc:
        parser.exit(2, f'{exc}\n')
    if opts.action == 'record':
        opts.fixtures.write_text(json_text(recorded), encoding='utf-8')
    opts.trace.write_text(json_text(trace), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
