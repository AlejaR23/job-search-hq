# Context Server

The Context Server is a read-only MCP server that runs over stdio with Python 3.12 and the standard library. It combines a Jira issue and its linked Notion section into one compact packet per ticket.

| Tool | What it returns |
| --- | --- |
| `get_packet(key)` | A compact ticket packet with the linked specification and latest comment when available. |
| `list_open(limit=10)` | The key, title, and status of tickets outside Done. |
| `get_spec_section(page_id, heading)` | The text of one Notion section. |
| `search_tickets(query, limit=5)` | The key, title, and status of tickets whose title or goal matches the query. |

## Environment variables

- `PACKET_SOURCE`
- `JIRA_BASE_URL`
- `JIRA_EMAIL`
- `JIRA_API_TOKEN`
- `NOTION_TOKEN`

Each teammate should use their own Jira API token and Notion integration token with read-only access to the relevant issues and pages. Never share tokens or commit them to the repository. Set the Jira and Notion variables in the environment that launches Claude Code so the server can inherit them.

## Register in Claude Code

Replace `<absolute path>` with the path to your checkout.

```sh
claude mcp add careerhq-context -s user -e PACKET_SOURCE=live -- python "<absolute path>/tools/context-server/server.py"
```

## Run the tests

Run these commands from the repository root. The tests use fictional fixtures and fake HTTP responses.

```sh
python -I tools/context-server/tests/test_server.py
python -I tools/context-server/tests/test_parsing.py
python -I tools/context-server/tests/test_live.py
```
