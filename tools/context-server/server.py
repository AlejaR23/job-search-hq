"""Read-only MCP server using newline-delimited JSON-RPC on stdio."""

from datetime import datetime
import json
import math
import os
import re
import sys
from urllib.parse import unquote, urlsplit
from uuid import UUID

from sources import FixtureJira, FixtureNotion, JiraClient, NotionClient, PAGE_ID
from sources import SourceError, SourceNotFound


PROTOCOL_VERSION = "2025-06-18"
TRUNCATION_MARKER = "…[truncated]"
SECRET = re.compile(
    r"(?:token|secret|api[_-]?key|password)\s*[:=]\s*\S+|(?:sk-|ATATT)[\w./+=-]+",
    re.IGNORECASE,
)
URL = re.compile(r"(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>]+", re.IGNORECASE)
SPEC_LINK = re.compile(rf"(?:^|-)({PAGE_ID.pattern})$", re.IGNORECASE)


def json_text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def plain(text):
    text = SECRET.sub("[redacted]", text)
    return URL.sub("", text).strip()


def truncate(text, maximum):
    if len(text) <= maximum:
        return text
    return text[:maximum - len(TRUNCATION_MARKER)] + TRUNCATION_MARKER


def adf_lines(node):
    if isinstance(node, str):
        return [node]
    if not isinstance(node, dict):
        return []
    kind = node.get("type")
    if kind == "text":
        return [node["text"]]
    if kind == "hardBreak":
        return ["\n"]
    if kind in {"heading", "paragraph", "codeBlock"}:
        return ["".join(line for child in node.get("content", []) for line in adf_lines(child))]
    return [line for child in node.get("content", []) for line in adf_lines(child)]


def adf_sections(description):
    sections = {}
    current = None
    if not isinstance(description, dict):
        return sections
    for block in description.get("content", []):
        if block["type"] == "heading":
            current = " ".join(adf_lines(block)).strip().casefold()
            sections.setdefault(current, [])
        elif current == "goal":
            sections[current].extend(filter(None, map(plain, adf_lines(block))))
        elif current is not None and block["type"] == "bulletList":
            items = (
                plain("\n".join(adf_lines(item)))
                for item in block.get("content", [])
                if item["type"] == "listItem"
            )
            sections[current].extend(filter(None, items))
    return sections


def adf_links(node):
    if isinstance(node, str):
        for match in URL.finditer(node):
            yield match[0].rstrip(".,;:!?)]}\"'"), ""
        return
    if not isinstance(node, dict):
        return
    if node.get("type") == "inlineCard":
        href = node.get("attrs", {}).get("url")
        if href:
            yield href, ""
    for mark in node.get("marks", []):
        if mark["type"] == "link":
            yield mark["attrs"]["href"], " ".join(adf_lines(node))
    if node.get("type") == "text":
        yield from adf_links(node["text"])
    for child in node.get("content", []):
        yield from adf_links(child)


def spec_reference(description):
    for href, label in adf_links(description):
        try:
            url = urlsplit(href)
        except ValueError:
            continue
        if url.scheme == "https" and url.hostname in {"notion.so", "www.notion.so"}:
            slug = unquote(url.path.rstrip("/").rsplit("/", 1)[-1])
            match = SPEC_LINK.search(slug)
            if match:
                heading = slug[:match.start()].replace("-", " ").strip()
                return str(UUID(match[1])), heading or label.strip()
    return None


def issue_goal(description, sections):
    if "goal" in sections:
        return "\n".join(sections["goal"])
    return plain("\n".join(adf_lines(description)))[:600]


def latest_comment(fields):
    comments = (fields.get("comment") or {}).get("comments", [])
    if not comments:
        return ""
    latest = max(comments, key=lambda comment: datetime.fromisoformat(comment["created"]))
    return truncate(plain("\n".join(adf_lines(latest["body"]))), 400)


def notion_block_text(block):
    kind = block["type"]
    text = "".join(part["plain_text"] for part in block.get(kind, {}).get("rich_text", []))
    return f"- {text}" if kind == "bulleted_list_item" and text else text


def find_section(page, heading):
    target = heading.strip().casefold()
    selected = None
    lines = []
    for block in page["results"]:
        kind = block["type"]
        text = notion_block_text(block)
        if kind in {"heading_1", "heading_2", "heading_3"}:
            if selected is not None:
                break
            if target and text.strip().casefold() == target:
                selected = text
        elif selected is not None and text:
            lines.append(text)
    if selected is None:
        raise SourceNotFound("Unknown Notion section heading.")
    return plain(selected), plain("\n".join(lines))


def issue_summary(issue):
    fields = issue["fields"]
    return {
        "key": plain(issue["key"]),
        "title": plain(fields["summary"]),
        "status": plain(fields["status"]["name"]),
    }


def packet_from_issue(issue, get_page):
    fields = issue["fields"]
    description = fields.get("description")
    sections = adf_sections(description)
    reference = spec_reference(description)
    spec = None
    if reference is not None:
        page_id, heading = reference
        page = get_page(page_id)
        try:
            heading, spec_text = find_section(page, heading)
        except SourceNotFound:
            heading = plain(heading)
            spec_text = plain("\n".join(filter(None, map(notion_block_text, page["results"]))))
        spec = {"page_id": page_id, "heading": heading, "text": truncate(spec_text, 1200)}
    return {
        **issue_summary(issue),
        "goal": issue_goal(description, sections),
        "done_when": sections.get("done when", []),
        "files": sections.get("files", []),
        "do_not_change": sections.get("do not change", []),
        "spec": spec,
        "last_comment": latest_comment(fields),
    }


class TicketTools:
    def __init__(self, jira, notion):
        self.jira = jira
        self.notion = notion

    def get_packet(self, key):
        return packet_from_issue(self.jira.get_issue(key), self.notion.get_page)

    def list_open(self, limit=10):
        rows = (issue_summary(issue) for issue in self.jira.iter_issues())
        return [row for row in rows if row["status"].casefold() != "done"][:limit]

    def get_spec_section(self, page_id, heading):
        _, section = find_section(self.notion.get_page(page_id), heading)
        return truncate(section, 2000)

    def search_tickets(self, query, limit=5):
        matches = []
        query = query.casefold()
        for issue in self.jira.iter_issues():
            row = issue_summary(issue)
            description = issue["fields"].get("description")
            goal = issue_goal(description, adf_sections(description)).casefold()
            if query in row["title"].casefold() or query in goal:
                matches.append(row)
        return matches[:limit]


def create_ticket_tools(source=None):
    if source is None:
        source = os.environ.get("PACKET_SOURCE", "fixtures")
    if source == "fixtures":
        return TicketTools(FixtureJira(), FixtureNotion())
    if source == "live":
        return TicketTools(JiraClient(), NotionClient())
    raise SourceError("PACKET_SOURCE must be fixtures or live.")


def tool(name, description, required, **properties):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


STRING = {"type": "string", "minLength": 1}
TOOLS = [
    tool("get_packet", "Get a compact ticket packet.", ["key"], key=STRING),
    tool("list_open", "List non-Done tickets.", [],
         limit={"type": "integer", "minimum": 0, "default": 10}),
    tool("get_spec_section", "Read one Notion section.", ["page_id", "heading"],
         page_id=STRING, heading=STRING),
    tool("search_tickets", "Search ticket titles and goals.", ["query"], query=STRING,
         limit={"type": "integer", "minimum": 0, "default": 5}),
]
TOOL_SCHEMAS = {entry["name"]: entry["inputSchema"] for entry in TOOLS}


def valid_arguments(arguments, schema):
    if not isinstance(arguments, dict) or not set(schema["required"]) <= arguments.keys():
        return False
    properties = schema["properties"]
    for name, value in arguments.items():
        if name not in properties:
            return False
        if properties[name]["type"] == "string":
            if not isinstance(value, str) or not value.strip():
                return False
        elif type(value) is not int or value < 0:
            return False
    return True


def tool_result(text, is_error=False):
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def rpc_error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def handle_request(message, ticket_tools=None):
    if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
            or not isinstance(message.get("method"), str)):
        return rpc_error(None, -32600, "Invalid request.")
    method = message["method"]
    if "id" not in message or method == "notifications/initialized":
        return None
    request_id = message["id"]
    if type(request_id) not in (str, int, float, type(None)):
        return rpc_error(None, -32600, "Invalid request ID.")
    if isinstance(request_id, float) and not math.isfinite(request_id):
        return rpc_error(None, -32600, "Invalid request ID.")
    if method == "initialize":
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "careerhq-context-server", "version": "0.1.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        params = message.get("params")
        name = params.get("name") if isinstance(params, dict) else None
        if not isinstance(name, str) or name not in TOOL_SCHEMAS:
            return rpc_error(request_id, -32602, "Unknown tool.")
        arguments = params.get("arguments", {})
        if not valid_arguments(arguments, TOOL_SCHEMAS[name]):
            result = tool_result("Invalid tool arguments.", is_error=True)
        else:
            try:
                if ticket_tools is None:
                    ticket_tools = create_ticket_tools()
                value = getattr(ticket_tools, name)(**arguments)
                result = tool_result(value if isinstance(value, str) else json_text(value))
            except SourceError as error:
                result = tool_result(str(error), is_error=True)
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                result = tool_result("Could not read source data.", is_error=True)
    else:
        return rpc_error(request_id, -32601, "Method not found.")
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def reject_constant(_value):
    raise ValueError("Invalid JSON constant.")


def main():
    try:
        ticket_tools = create_ticket_tools()
    except SourceError as error:
        raise SystemExit(str(error)) from None
    for index, line in enumerate(sys.stdin.buffer):
        try:
            encoding = "utf-8-sig" if index == 0 else "utf-8"
            message = json.loads(line.decode(encoding), parse_constant=reject_constant)
        except (ValueError, RecursionError):
            response = rpc_error(None, -32700, "Parse error.")
        else:
            response = handle_request(message, ticket_tools)
        if response is not None:
            # ASCII escaping at the wire boundary also handles lone JSON surrogates.
            sys.stdout.write(json.dumps(response, separators=(",", ":")) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
