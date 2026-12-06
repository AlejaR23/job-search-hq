"""Compare raw source JSON with the compact MCP packet text."""

import argparse
import json

from server import create_ticket_tools, handle_request, json_text, packet_from_issue
from sources import FIXTURES, SourceError, source_json


def rpc(ticket_tools, method, **params):
    response = handle_request(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, ticket_tools
    )
    result = response["result"]
    if result.get("isError"):
        raise RuntimeError(result["content"][0]["text"])
    return result


def measure_live(key):
    ticket_tools = create_ticket_tools("live")
    raw_issue = ticket_tools.jira.raw_issue(key)
    raw_chars = len(raw_issue)

    def get_page(page_id):
        nonlocal raw_chars
        raw_page = ticket_tools.notion.raw_page(page_id)
        raw_chars += len(raw_page)
        return source_json(raw_page)

    packet = packet_from_issue(source_json(raw_issue), get_page)
    packet_chars = len(json_text(packet))
    print(f"{'Raw chars':>11}{'Raw tokens':>12}{'Packet chars':>14}{'Packet tokens':>15}")
    print(f"{raw_chars:>11,}{raw_chars / 4:>12,.1f}{packet_chars:>14,}{packet_chars / 4:>15,.1f}")


def measure_fixtures():
    ticket_tools = create_ticket_tools("fixtures")
    jira, notion = ticket_tools.jira, ticket_tools.notion
    print(f"{'Ticket':<8}{'Raw chars':>11}{'Raw tokens':>12}"
          f"{'Packet chars':>14}{'Packet tokens':>15}{'Ratio':>9}")
    for issue in jira.iter_issues():
        key = issue["key"]
        result = rpc(ticket_tools, "tools/call", name="get_packet", arguments={"key": key})
        packet_text = result["content"][0]["text"]
        page_id = json.loads(packet_text)["spec"]["page_id"]
        raw_chars = len(jira.raw_issue(key)) + len(notion.raw_page(page_id))
        packet_chars = len(packet_text)
        print(f"{key:<8}{raw_chars:>11,}{raw_chars / 4:>12,.1f}"
              f"{packet_chars:>14,}{packet_chars / 4:>15,.1f}{raw_chars / packet_chars:>8.1f}x")

    tool_chars = len(json_text(rpc(ticket_tools, "tools/list")))
    baseline = (FIXTURES / "baseline_tools_note.md").read_text(encoding="utf-8").splitlines()[0]
    print(f"\n{'tools/list result':<22}{'Chars':>10}{'Est. tokens':>14}")
    print(f"{'This server':<22}{tool_chars:>10,}{tool_chars / 4:>14,.1f}")
    print(f"{'Official MCP':<22}{'pending':>10}{'pending':>14}")
    print(baseline)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", metavar="KEY", help="measure one live Jira ticket")
    args = parser.parse_args()
    if args.live is None:
        measure_fixtures()
    else:
        try:
            measure_live(args.live)
        except SourceError as error:
            parser.exit(1, f"{error}\n")
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            parser.exit(1, "Could not read source data.\n")


if __name__ == "__main__":
    main()
