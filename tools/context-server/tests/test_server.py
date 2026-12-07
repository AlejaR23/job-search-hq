import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from server import handle_request
from sources import FixtureJira, FixtureNotion


PAGE_ONE = "4e7bb5d8-56bd-42e9-994e-000000000001"
PAGE_TWO = "4e7bb5d8-56bd-42e9-994e-000000000002"
SECRET = "sk-fixture-example-0001"
MARKER = "…[truncated]"
TOOL_NAMES = ["get_packet", "list_open", "get_spec_section", "search_tickets"]


def request(method, params=None, request_id=1):
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def call(name, **arguments):
    response = handle_request(request("tools/call", {"name": name, "arguments": arguments}))
    return response["result"]


def content(result):
    return result["content"][0]["text"]


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"PACKET_SOURCE": "fixtures"}))

    def test_initialize_and_list_exactly_four_tools(self):
        result = handle_request(request("initialize"))["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertIn("tools", result["capabilities"])
        tools = handle_request(request("tools/list"))["result"]["tools"]
        self.assertEqual([tool["name"] for tool in tools], TOOL_NAMES)

    def test_packet_extracts_adf_and_matching_section_only(self):
        packet = json.loads(content(call("get_packet", key="HQ-1")))
        self.assertEqual(set(packet), {
            "key", "title", "status", "goal", "done_when", "files",
            "do_not_change", "spec", "last_comment",
        })
        self.assertEqual(packet["key"], "HQ-1")
        self.assertEqual(packet["status"], "In Progress")
        self.assertEqual(packet["goal"], "Keep the selected review filter after a reload.")
        self.assertEqual(packet["done_when"], [
            "Restore the saved filter after reload.",
            "Use All jobs when the saved filter is invalid.",
        ])
        self.assertEqual(packet["files"], ["ui/review.js", "tests/review.test.js"])
        self.assertEqual(packet["do_not_change"], ["The export format."])
        self.assertEqual(packet["spec"], {
            "page_id": PAGE_ONE,
            "heading": "Review filters",
            "text": "Store the selected filter in local storage.\n- Fall back to All jobs.",
        })
        self.assertEqual(packet["last_comment"], "Confirmed the fallback. [redacted]")

    def test_packets_are_at_least_five_times_smaller(self):
        jira, notion = FixtureJira(), FixtureNotion()
        for key in ("HQ-1", "HQ-2", "HQ-3"):
            with self.subTest(key=key):
                packet_text = content(call("get_packet", key=key))
                page_id = json.loads(packet_text)["spec"]["page_id"]
                raw_chars = len(jira.raw_issue(key)) + len(notion.raw_page(page_id))
                self.assertGreaterEqual(raw_chars, 5 * len(packet_text))

    def test_redaction_across_tools(self):
        raw = FixtureJira().raw_issue("HQ-1")
        self.assertIn(SECRET, raw)
        args_by_tool = {
            "get_packet": [{"key": key} for key in ("HQ-1", "HQ-2", "HQ-3")],
            "list_open": [{}],
            "get_spec_section": [
                {"page_id": PAGE_ONE, "heading": "Review filters"},
                {"page_id": PAGE_TWO, "heading": "Export behavior"},
            ],
            "search_tickets": [{"query": query} for query in ("filter", SECRET, "ATATT")],
        }
        for name, cases in args_by_tool.items():
            for arguments in cases:
                with self.subTest(name=name, arguments=arguments):
                    output = content(call(name, **arguments))
                    for value in (SECRET, "ATATTfixture0002", "fixture-password-value"):
                        self.assertNotIn(value, output)
        self.assertIn("[redacted]", content(call("get_packet", key="HQ-1")))
        self.assertIn("[redacted]", content(call("get_packet", key="HQ-2")))
        self.assertIn("[redacted]", content(call("get_packet", key="HQ-3")))
        self.assertEqual(json.loads(content(call("search_tickets", query=SECRET))), [])
        self.assertEqual(json.loads(content(call("search_tickets", query="ATATT"))), [])

    def test_errors_and_notifications(self):
        for name, arguments in (
            ("get_packet", {"key": "HQ-999"}),
            ("get_spec_section", {"page_id": "missing", "heading": "Missing"}),
            ("get_spec_section", {"page_id": PAGE_ONE, "heading": "Missing"}),
        ):
            result = call(name, **arguments)
            self.assertIs(result["isError"], True)
            self.assertEqual(len(content(result).splitlines()), 1)
        self.assertEqual(handle_request(request("unknown"))["error"]["code"], -32601)
        self.assertIsNone(handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(handle_request(request("ping"))["result"], {})

    def test_section_and_comment_truncation(self):
        section = content(call("get_spec_section", page_id=PAGE_TWO, heading="Export behavior"))
        self.assertEqual(len(section), 2000)
        self.assertTrue(section.endswith(MARKER))
        packet = json.loads(content(call("get_packet", key="HQ-3")))
        self.assertEqual(len(packet["spec"]["text"]), 1200)
        self.assertTrue(packet["spec"]["text"].endswith(MARKER))
        self.assertEqual(len(packet["last_comment"]), 400)
        self.assertTrue(packet["last_comment"].endswith(MARKER))

    def test_list_and_search_filters(self):
        self.assertEqual(
            [row["key"] for row in json.loads(content(call("list_open")))],
            ["HQ-1", "HQ-2"],
        )
        self.assertEqual(len(json.loads(content(call("list_open", limit=1)))), 1)
        matches = json.loads(content(call("search_tickets", query="AFTER A RELOAD", limit=1)))
        self.assertEqual(matches, [
            {"key": "HQ-1", "title": "Remember review filters", "status": "In Progress"},
        ])

    def test_server_stdio(self):
        messages = [
            request("initialize", request_id="init"),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            request("tools/list", request_id=2),
            request("tools/call", {"name": "get_packet", "arguments": {"key": "HQ-1"}}, 3),
            request("ping", request_id=4),
        ]
        process = subprocess.run(
            [sys.executable, "server.py"], cwd=ROOT, encoding="utf-8",
            input="\n".join(map(json.dumps, messages)) + "\n",
            capture_output=True, timeout=10, check=True,
        )
        responses = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual([response["id"] for response in responses], ["init", 2, 3, 4])
        self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual([tool["name"] for tool in responses[1]["result"]["tools"]], TOOL_NAMES)
        self.assertEqual(json.loads(content(responses[2]["result"]))["key"], "HQ-1")
        self.assertEqual(responses[3]["result"], {})
        self.assertEqual(process.stderr, "")

    def test_stdio_ignores_bom_only_on_first_line(self):
        ping = json.dumps(request("ping"))
        process = subprocess.run(
            [sys.executable, "server.py"], cwd=ROOT, encoding="utf-8",
            input=f"\ufeff{ping}\n\ufeff{ping}\n{ping}\n",
            capture_output=True, timeout=10, check=True,
        )
        first, second, third = map(json.loads, process.stdout.splitlines())
        self.assertEqual(first["result"], {})
        self.assertEqual(second["error"]["code"], -32700)
        self.assertEqual(third["result"], {})


if __name__ == "__main__":
    unittest.main()
