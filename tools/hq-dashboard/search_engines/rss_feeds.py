"""Read recent job leads from configured RSS and Atom feeds."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

_spec = spec_from_file_location('source_preferences', Path(__file__).resolve().parents[1] / 'user_prefs.py')
_preferences = module_from_spec(_spec)
_spec.loader.exec_module(_preferences)

posting_text = _preferences._component('posting_text')
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

LABEL = 'RSS and Atom feeds'
PACE, CAP, TIMEOUT = _preferences.TRANSPORT['rss_feeds']
ATOM = '{http://www.w3.org/2005/Atom}'
ACCEPT = 'application/rss+xml, application/atom+xml, application/xml, text/xml'


def enabled(settings):
    urls = settings.get('urls')
    return isinstance(urls, list) and any(map(web_url, urls))


class FeedTree(ElementTree.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ElementTree.ParseError('Feed XML cannot contain a DOCTYPE.')


def web_url(url):
    if not isinstance(url, str) or not url or any(char.isspace() or ord(char) < 32 for char in url):
        return False
    try:
        parts = urlsplit(url)
        return (parts.scheme in ('http', 'https') and parts.hostname
                and parts.username is None and parts.password is None
                and parts.port in (None, 80 if parts.scheme == 'http' else 443))
    except ValueError:
        return False


def entries(root):
    if root.tag == 'rss':
        for item in root.findall('channel/item'):
            yield item.findtext('title', ''), item.findtext('link', ''), item.findtext('pubDate', '')
    elif root.tag == ATOM + 'feed':
        for item in root.findall(ATOM + 'entry'):
            link = next((node.get('href', '') for node in item.findall(ATOM + 'link')
                         if node.get('rel', 'alternate') == 'alternate' and node.get('href')), '')
            yield item.findtext(ATOM + 'title', ''), link, item.findtext(ATOM + 'published', '')


def publication_day(value):
    value = value.strip()
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        try:
            return parsedate_to_datetime(value).date()
        except (ValueError, OverflowError):
            return None


def read(fetch, queries, settings, *, day=None, max_age_days=_preferences.REVIEW_AGE, languages=()):
    day = day or date.today()
    cutoff = day - timedelta(days=max_age_days)
    configured = settings.get('urls', [])
    if not isinstance(configured, list):
        return
    urls = dict.fromkeys(url for url in configured if web_url(url))
    failure = None
    for source in list(urls)[:CAP]:
        try:
            raw = fetch('GET', source, headers={'Accept': ACCEPT})
        except (HTTPException, OSError, ValueError) as error:
            failure = failure or error
            continue
        if not isinstance(raw, (bytes, str)):
            continue
        try:
            root = ElementTree.fromstring(raw, parser=ElementTree.XMLParser(target=FeedTree()))
        except (ElementTree.ParseError, ValueError, LookupError):
            continue
        for title, link, published in entries(root):
            posted = publication_day(published) or posting_text.relative_day(published, day, languages)
            if not (posted and cutoff <= posted <= day and title.strip() and link.strip()):
                continue
            try:
                url = urljoin(source, link.strip())
            except ValueError:
                continue
            if web_url(url):
                role, company = posting_text.feed_title(title, languages)
                yield dict(url=url, title=role, company=company)
    if failure:
        raise failure
