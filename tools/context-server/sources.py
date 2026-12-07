"""Read-only source adapters for Jira issues and Notion block lists."""

from base64 import b64encode
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID


FIXTURES = Path(__file__).resolve().parent / "fixtures"
ISSUE_KEY = re.compile(r"[A-Z][A-Z0-9]*-[0-9]+")
PAGE_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32}")


class SourceError(Exception):
    pass


class SourceNotFound(SourceError):
    pass


def required_env(name):
    value = os.environ.get(name)
    if not value:
        raise SourceError(f"Missing environment variable: {name}")
    return value


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Keep authorization on the configured request origin.
        return None


open_url = build_opener(NoRedirects()).open


def request_text(url, headers, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    try:
        request = Request(url, data=data, headers=headers)
        with open_url(request, timeout=15) as response:
            return response.read().decode("utf-8")
    except HTTPError as error:
        error.close()
        if error.code == 404:
            raise SourceNotFound("HTTP 404") from None
        raise SourceError(f"HTTP {error.code}") from None
    except (HTTPException, OSError, ValueError):
        raise SourceError("Source request failed.") from None


def source_json(raw):
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        raise SourceError("Invalid source JSON.") from None


def issue_key(key):
    key = key.upper()
    if not ISSUE_KEY.fullmatch(key):
        raise SourceNotFound("Unknown Jira issue key.")
    return key


def notion_page_id(page_id):
    page_id = page_id.lower()
    if not PAGE_ID.fullmatch(page_id):
        raise SourceNotFound("Unknown Notion page ID.")
    return str(UUID(page_id))


class FixtureJira:
    def raw_issue(self, key):
        key = issue_key(key)
        try:
            return (FIXTURES / "jira" / f"{key}.json").read_text(encoding="utf-8")
        except FileNotFoundError:
            raise SourceNotFound("Unknown Jira issue key.") from None

    def get_issue(self, key):
        return json.loads(self.raw_issue(key))

    def iter_issues(self):
        for path in sorted((FIXTURES / "jira").glob("*.json")):
            yield self.get_issue(path.stem)


class FixtureNotion:
    def raw_page(self, page_id):
        page_id = notion_page_id(page_id)
        try:
            return (FIXTURES / "notion" / f"{page_id}.json").read_text(encoding="utf-8")
        except FileNotFoundError:
            raise SourceNotFound("Unknown Notion page ID.") from None

    def get_page(self, page_id):
        return json.loads(self.raw_page(page_id))


class JiraClient:
    def __init__(self):
        self._base_url = required_env("JIRA_BASE_URL").rstrip("/")
        email = required_env("JIRA_EMAIL")
        token = required_env("JIRA_API_TOKEN")
        credentials = b64encode(f"{email}:{token}".encode("utf-8")).decode("ascii")
        self._headers = {"Authorization": f"Basic {credentials}", "Accept": "application/json"}
        self._project = os.environ.get("JIRA_PROJECT") or "CHQ"

    def raw_issue(self, key):
        key = issue_key(key)
        try:
            return request_text(
                f"{self._base_url}/rest/api/3/issue/{key}?fields=summary,status,description,comment,labels",
                self._headers,
            )
        except SourceNotFound:
            raise SourceNotFound(f"Unknown Jira issue key: {key}") from None

    def get_issue(self, key):
        return source_json(self.raw_issue(key))

    def iter_issues(self):
        raw = request_text(
            f"{self._base_url}/rest/api/3/search/jql",
            {**self._headers, "Content-Type": "application/json"},
            {
                "jql": f"project = {self._project} ORDER BY updated DESC",
                "fields": ["summary", "status", "description"],
                "maxResults": 50,
            },
        )
        yield from source_json(raw)["issues"]


class NotionClient:
    def __init__(self):
        token = required_env("NOTION_TOKEN")
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Notion-Version": "2022-06-28",
            "Accept": "application/json",
        }

    def raw_page(self, page_id):
        return json.dumps(self.get_page(page_id), ensure_ascii=False, separators=(",", ":"))

    def get_page(self, page_id):
        page_id = notion_page_id(page_id)
        url = f"https://api.notion.com/v1/blocks/{page_id}/children"
        params = {"page_size": 100}
        results = []
        for _ in range(5):
            page = source_json(request_text(f"{url}?{urlencode(params)}", self._headers))
            results.extend(page["results"])
            cursor = page.get("next_cursor")
            if not cursor:
                break
            params["start_cursor"] = cursor
        return {"results": results}
