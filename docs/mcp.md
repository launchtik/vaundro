# Use your interviews from an AI assistant (MCP)

Vaundro includes a read-only [MCP](https://modelcontextprotocol.io) server. It lets an
assistant such as Claude Code or Claude Desktop search your interviews and quote them.

It gives the assistant six tools: `list_projects`, `list_transcripts`, `search`,
`get_transcript`, `list_tags` and `get_highlights` (optionally by tag). It never changes
data and never calls an AI provider itself.

## What the assistant can see

The server acts as one Vaundro account, through that account's API token. The assistant sees
exactly the workspaces that account sees, and nothing else. Private projects that account
isn't on stay hidden from it here too. Anything it reads goes to the
assistant's own AI provider under that assistant's terms, not Vaundro's: think of it like
copying the text into that assistant yourself. Each `get_transcript` call is recorded in the
workspace's transcript access log. The [data page](https://vaundro.com/data#mcp) says more.

Use a **read** token, and delete it under **Account** when you stop using it.

## Claude Code, with Vaundro in Docker

Create a read token under **Account** in Vaundro, then:

```sh
claude mcp add vaundro -- docker compose -f /path/to/vaundro/docker-compose.yml exec -T -e VAUNDRO_TOKEN=vd_... api python -m app.mcp_server
```

## Claude Desktop

Add this to `claude_desktop_config.json` (Settings, Developer, Edit config) and restart
Claude:

```json
{
  "mcpServers": {
    "vaundro": {
      "command": "docker",
      "args": ["compose", "-f", "/path/to/vaundro/docker-compose.yml", "exec", "-T",
               "-e", "VAUNDRO_TOKEN=vd_...", "api", "python", "-m", "app.mcp_server"]
    }
  }
}
```

## Without Docker

Point the command at your virtualenv instead, for example
`/path/to/vaundro/.venv/bin/vaundro-mcp`, with `DATABASE_URL` and `VAUNDRO_TOKEN` set in
`env`.

## Over HTTP

To serve it over HTTP instead (`http://localhost:8001/mcp`):

```sh
python -m app.mcp_server --http --port 8001
```

Each client then sends its own token as `Authorization: Bearer vd_...`; requests without a
valid token get 401. Put it behind HTTPS like the app if anything outside the machine uses it.

Or let the web app serve it, with no second process: set `MCP_HTTP=true` and it answers at
`https://research.example.com/mcp`, behind the app's own HTTPS. Clients send their token the same
way. It is stateless and answers in plain JSON, so it works behind any proxy and with more than
one web process.

## Try it

Ask things like *"What did people in the invoicing study say about bank connections? Quote
them."*

## Limits

- Read only: the assistant can't add highlights or tags.
- On the hosted service the MCP server will be at `https://app.vaundro.com/mcp` from its launch.
  Each API token can make as many MCP and API requests a minute as its plan allows.
