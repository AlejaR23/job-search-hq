from base64 import b64encode
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import measure
from server import handle_request, main
from sources import JiraClient, NotionClient, SourceError, SourceNotFound


ENV = {
    "PACKET_SOURCE": "live",
    "JIRA_BASE_URL": "https://jira.example.invalid/",
    "JIRA_EMAIL": "account@example.invalid",
    "JIRA_API_TOKEN": "test-jira-credential",
    "NOTION_TOKEN": "test-notion-credential",
}
PAGE_ID = "4e7bb5d8-56bd-42e9-994e-000000000001"


def reply(payload):
    return BytesIO(json.dumps(payload).encode("utf-8"))


def http_error(status):
    sensitive = " ".join(ENV.values())
    return HTTPError(f"https://{sensitive}", status, sensitive,
                     {"Authorization": sensitive}, BytesIO(sensitive.encode("utf-8")))


def call(name, **arguments):
    return handle_request({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    })["result"]


def issue(description):
    return {
        "key": "CHQ-42",
        "fields": {
            "summary": "Private ticket title",
            "status": {"name": "In Progress"},
            "description": description,
        },
    }


def paragraph(text):
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


class LiveTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, ENV, clear=True)
        env.start()
        self.addCleanup(env.stop)
        opener = patch("sources.open_url")
        self.open_url = opener.start()
        self.addCleanup(opener.stop)

    def test_auth_headers_and_sanitized_errors(self):
        jira_auth = b64encode(f"{ENV['JIRA_EMAIL']}:{ENV['JIRA_API_TOKEN']}".encode()).decode()
        for fetch, authorization, version in (
            (lambda: JiraClient().get_issue("chq-42"), f"Basic {jira_auth}", None),
            (lambda: NotionClient().get_page(PAGE_ID), "Bearer test-notion-credential", "2022-06-28"),
        ):
            with self.subTest(version=version):
                error = http_error(403)
                error.headers["Authorization"] = authorization
                self.open_url.side_effect = error
                with self.assertRaisesRegex(SourceError, r"^HTTP 403$") as caught:
                    fetch()
                self.assertTrue(caught.exception.__suppress_context__)
                request = self.open_url.call_args.args[0]
                self.assertEqual(request.get_header("Authorization"), authorization)
                self.assertEqual(request.get_header("Notion-version"), version)
                self.assertEqual(self.open_url.call_args.kwargs, {"timeout": 15})
        self.open_url.side_effect = URLError(ENV["NOTION_TOKEN"])
        with self.assertRaisesRegex(SourceError, r"^Source request failed\.$"):
            NotionClient().get_page(PAGE_ID)

    def test_jira_issue_404_names_the_unknown_key(self):
        self.open_url.side_effect = http_error(404)
        result = call("get_packet", key="chq-42")
        self.assertIs(result["isError"], True)
        self.assertEqual(result["content"][0]["text"], "Unknown Jira issue key: CHQ-42")

    def test_notion_404_is_a_tool_error(self):
        self.open_url.side_effect = http_error(404)
        result = call("get_spec_section", page_id=PAGE_ID, heading="Spec")
        self.assertIs(result["isError"], True)
        self.assertEqual(result["content"][0]["text"], "HTTP 404")

    def test_issue_validation_and_jql_request(self):
        with self.assertRaises(SourceNotFound):
            JiraClient().raw_issue("../CHQ-42")
        with self.assertRaises(SourceNotFound):
            NotionClient().raw_page("../invalid")
        self.open_url.assert_not_called()

        self.open_url.side_effect = [reply(issue(None)), reply({"issues": [issue(None)]})]
        jira = JiraClient()
        self.assertEqual(jira.get_issue("chq-42"), issue(None))
        self.assertEqual(list(jira.iter_issues()), [issue(None)])
        get_request, search_request = [call.args[0] for call in self.open_url.call_args_list]
        self.assertEqual(get_request.get_method(), "GET")
        self.assertEqual(get_request.full_url, ENV["JIRA_BASE_URL"] +
                         "rest/api/3/issue/CHQ-42?fields=summary,status,description,comment,labels")
        self.assertEqual(search_request.get_method(), "POST")
        self.assertEqual(search_request.full_url, ENV["JIRA_BASE_URL"] + "rest/api/3/search/jql")
        self.assertEqual(json.loads(search_request.data), {
            "jql": "project = CHQ ORDER BY updated DESC",
            "fields": ["summary", "status", "description"],
            "maxResults": 50,
        })

    def test_notion_pagination_stops_at_five_pages(self):
        self.open_url.side_effect = [
            reply({"results": [{"id": index}], "next_cursor": f"cursor+{index}/="})
            for index in range(5)
        ]
        result = NotionClient().get_page(PAGE_ID.replace("-", ""))
        self.assertEqual(result, {"results": [{"id": index} for index in range(5)]})
        self.assertEqual(self.open_url.call_count, 5)
        for index, call_args in enumerate(self.open_url.call_args_list):
            request = call_args.args[0]
            url = urlsplit(request.full_url)
            expected = {"page_size": ["100"]}
            if index:
                expected["start_cursor"] = [f"cursor+{index - 1}/="]
            self.assertEqual(parse_qs(url.query), expected)
            self.assertEqual(url.path, f"/v1/blocks/{PAGE_ID}/children")
            self.assertEqual(request.get_method(), "GET")

    def test_packet_without_headings(self):
        description = {"type": "doc", "content": [paragraph("a" * 610)]}
        for value, expected in ((description, "a" * 600), (None, "")):
            with self.subTest(description_is_null=value is None):
                self.open_url.reset_mock()
                self.open_url.return_value = reply(issue(value))
                result = call("get_packet", key="CHQ-42")
                self.assertIs(result["isError"], False)
                packet = json.loads(result["content"][0]["text"])
                self.assertEqual(packet["goal"], expected)
                self.assertEqual(packet["done_when"], [])
                self.assertEqual(packet["files"], [])
                self.assertEqual(packet["do_not_change"], [])
                self.assertIsNone(packet["spec"])
                self.open_url.assert_called_once()

    def test_live_missing_variable_names_only_that_variable(self):
        for name in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "NOTION_TOKEN"):
            with self.subTest(name=name), patch.dict(os.environ):
                del os.environ[name]
                with self.assertRaises(SystemExit) as caught:
                    main()
                self.assertEqual(str(caught.exception), f"Missing environment variable: {name}")
        self.open_url.assert_not_called()

    def test_live_measurement_prints_counts_and_uses_one_snapshot(self):
        description = {"type": "doc", "content": [paragraph("Private goal")]}
        description["content"][0]["content"].append({
            "type": "text", "text": " Spec",
            "marks": [{"type": "link", "attrs": {"href": f"https://notion.so/{PAGE_ID}"}}],
        })
        blocks = [
            {"type": "heading_2", "heading_2": {"rich_text": [{"plain_text": "Spec"}]}},
            {"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "Private spec"}]}},
        ]
        raw_issue = json.dumps(issue(description))
        raw_page = json.dumps({"results": blocks}, separators=(",", ":"))
        self.open_url.side_effect = [BytesIO(raw_issue.encode()), reply({"results": blocks})]
        output = StringIO()
        with patch.dict(os.environ, {"PACKET_SOURCE": "fixtures"}), \
                patch("sys.argv", ["measure.py", "--live", "CHQ-42"]), redirect_stdout(output):
            measure.main()
        heading, counts = output.getvalue().splitlines()
        self.assertEqual(heading.split(), ["Raw", "chars", "Raw", "tokens",
                                          "Packet", "chars", "Packet", "tokens"])
        raw_chars, raw_tokens, packet_chars, packet_tokens = counts.replace(",", "").split()
        self.assertEqual(int(raw_chars), len(raw_issue) + len(raw_page))
        self.assertEqual(raw_tokens, f"{int(raw_chars) / 4:.1f}")
        self.assertGreater(int(packet_chars), 0)
        self.assertEqual(packet_tokens, f"{int(packet_chars) / 4:.1f}")
        self.assertEqual(self.open_url.call_count, 2)


if __name__ == "__main__":
    unittest.main()
