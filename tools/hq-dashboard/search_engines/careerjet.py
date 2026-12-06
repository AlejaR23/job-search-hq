"""Careerjet search leads."""
import base64
from ipaddress import ip_address
from urllib.parse import urlencode

LABEL = 'Careerjet'


def enabled(settings):
    return bool(settings.get('key'))


def read(fetch, queries, settings):
    hits = []
    credentials = base64.b64encode((settings['key'] + ':').encode()).decode()
    caller = str(ip_address(settings.get('user_ip', '127.0.0.1')))
    for query in queries:
        locale = query.get('market') or settings.get('locale')
        if not locale:
            raise ValueError('No Careerjet locale was supplied.')
        params = urlencode(dict(locale_code=locale,
                                keywords=query['words'], location=query['place'], page_size=20,
                                user_ip=caller, user_agent='JobSearchHQ/1.0'))
        data = fetch('GET', 'https://search.api.careerjet.net/v4/query?' + params,
                     headers={'Authorization': 'Basic ' + credentials})
        rows = data.get('jobs') if isinstance(data, dict) else None
        if not isinstance(rows, list) or data.get('error'):
            raise ValueError('The provider rejected this query.')
        hits.extend(dict(url=row.get('url', ''), title=row.get('title', ''), company=row.get('company', ''))
                    for row in rows)
    return hits
