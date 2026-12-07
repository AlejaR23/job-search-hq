from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from server import TRUNCATION_MARKER, packet_from_issue


PAGE_ID = "4e7bb5d8-56bd-42e9-994e-000000000003"
PAGE_URL = f"https://www.notion.so/{PAGE_ID.replace('-', '')}"
SPEC_URL = PAGE_URL.replace("notion.so/", "notion.so/Login-lockout-")


def adf_block(kind, *content):
    block = {"type": kind, "content": list(content)}
    if kind == "heading":
        block["attrs"] = {"level": 2}
    return block


def adf_text(text):
    return {"type": "text", "text": text}


def issue_with_spec(*spec_nodes):
    return {
        "key": "CHQ-42",
        "fields": {
            "summary": "Add login lockout",
            "status": {"name": "Open"},
            "description": {
                "type": "doc",
                "version": 1,
                "content": [
                    adf_block("heading", adf_text("Goal")),
                    adf_block("paragraph", adf_text("Limit repeated login attempts.")),
                    adf_block("heading", adf_text("Do not change")),
                    adf_block("bulletList", adf_block(
                        "listItem", adf_block("paragraph", adf_text("The password hashing.")),
                    )),
                    adf_block("paragraph", adf_text("Spec: "), *spec_nodes),
                ],
            },
        },
    }


def notion_block(kind, text):
    return {"type": kind, kind: {"rich_text": [{"plain_text": text}]}}


class ParsingTests(unittest.TestCase):
    def test_spec_url_formats_match_slug_heading(self):
        page = {"results": [
            notion_block("paragraph", "Page introduction."),
            notion_block("heading_2", "Login lockout"),
            notion_block("paragraph", "Lock the account after repeated attempts."),
            notion_block("heading_2", "Account recovery"),
            notion_block("paragraph", "Send a recovery message."),
        ]}
        forms = {
            "inline card": {"type": "inlineCard", "attrs": {"url": SPEC_URL}},
            "link mark": {
                **adf_text("Open the specification"),
                "marks": [{"type": "link", "attrs": {"href": SPEC_URL}}],
            },
            "plain text": adf_text(f"<{SPEC_URL}?source=jira#section>"),
        }
        for form, node in forms.items():
            with self.subTest(form=form):
                get_page = Mock(return_value=page)
                packet = packet_from_issue(issue_with_spec(node), get_page)
                get_page.assert_called_once_with(PAGE_ID)
                self.assertEqual(packet["spec"], {
                    "page_id": PAGE_ID,
                    "heading": "Login lockout",
                    "text": "Lock the account after repeated attempts.",
                })

    def test_unmatched_or_absent_heading_falls_back_to_page_excerpt(self):
        introduction = "Page introduction."
        page = {"results": [
            notion_block("paragraph", introduction),
            notion_block("heading_2", "Overview"),
            notion_block("paragraph", "A" * 1200),
        ]}
        full_text = f"{introduction}\nOverview\n" + "A" * 1200
        expected = full_text[:1200 - len(TRUNCATION_MARKER)] + TRUNCATION_MARKER
        for url in (SPEC_URL, PAGE_URL):
            with self.subTest(url=url):
                get_page = Mock(return_value=page)
                packet = packet_from_issue(issue_with_spec(adf_text(url)), get_page)
                get_page.assert_called_once_with(PAGE_ID)
                self.assertEqual(packet["spec"]["page_id"], PAGE_ID)
                self.assertEqual(packet["spec"]["text"], expected)

    def test_paragraph_after_bullets_is_not_a_list_item(self):
        issue = issue_with_spec({"type": "inlineCard", "attrs": {"url": SPEC_URL}})
        packet = packet_from_issue(issue, Mock(return_value={"results": []}))
        self.assertEqual(packet["do_not_change"], ["The password hashing."])
        self.assertEqual(packet["goal"], "Limit repeated login attempts.")


if __name__ == "__main__":
    unittest.main()
