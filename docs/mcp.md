# Use your interviews from Claude (MCP)

Vaundro includes a read-only [MCP](https://modelcontextprotocol.io) server. With it, Claude
(Claude Code or Claude Desktop) or another MCP client can search your interviews and quote
them in its answers.

It gives the assistant six tools:

| Tool | What it does |
|---|---|
| `list_projects` | The projects the account can see, optionally in one workspace |
| `list_transcripts` | The interviews in a project |
| `search` | Full-text search across transcripts and highlights, by project, workspace or tag |
| `get_transcript` | One interview's text, in parts of up to 40,000 characters |
| `list_tags` | Tags with how many highlights, interviews and participants each has |
| `get_highlights` | A project's highlights, optionally with one tag |

It never changes data and never calls an AI provider itself: the assistant does the thinking,
Vaundro only answers its questions.

## What the assistant can see

The server acts as one Vaundro account, through that account's API token. The assistant sees
exactly the workspaces that account sees, and nothing else. Private projects that account
isn't on stay hidden from it here too. Anything it reads goes to the assistant's own AI
provider under that assistant's terms, not Vaundro's: think of it like copying the text into
that assistant yourself. Each `get_transcript` call is recorded in the workspace's transcript
access log. The [data page](https://vaundro.com/data#mcp) says more.

## 1. Make a token

In Vaundro, open **Account**, API tokens, and create a token with the scope **read**. It is
shown once; copy it (it starts with `vd_`). Delete it there when you stop using it. A password reset or turning on two-factor sign-in deletes the
account's tokens, so make a new one after either. A write token
works too, but MCP never needs more.

## 2. Pick how Claude reaches Vaundro

| Your setup | Use |
|---|---|
| The hosted service at app.vaundro.com | [Over HTTP](#over-http), with `https://app.vaundro.com/mcp` |
| Vaundro over HTTPS with `MCP_HTTP=true` on a server you run | [Over HTTP](#over-http) |
| Vaundro in Docker on the same machine as Claude | [Docker, on one machine](#docker-on-one-machine) |
| Vaundro installed without Docker on the same machine | [Without Docker](#without-docker) |

### Over HTTP

On the hosted service this is already on: use `https://app.vaundro.com/mcp` in the examples below.

On your own server, set `MCP_HTTP=true` and restart. The web app then also answers MCP at `/mcp`
behind its own HTTPS, for example `https://research.example.com/mcp`. It is stateless and
answers in plain JSON, so it works behind any proxy and with more than one web process.

**Claude Code:**

```sh
claude mcp add --transport http vaundro https://research.example.com/mcp \
  --header "Authorization: Bearer vd_..."
```

**Claude Desktop** connects to MCP servers on your own computer, so it reaches an HTTP server
through the small `mcp-remote` bridge (it needs [Node.js](https://nodejs.org)). Open Settings,
Developer, Edit config, add this to `claude_desktop_config.json` and restart Claude:

```json
{
  "mcpServers": {
    "vaundro": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://research.example.com/mcp",
               "--header", "Authorization:${VAUNDRO_AUTH}"],
      "env": { "VAUNDRO_AUTH": "Bearer vd_..." }
    }
  }
}
```

Requests without a valid token get 401.

Claude's Connectors settings on claude.ai expect a sign-in through OAuth. Vaundro's MCP server
takes an API token instead, so it can't be added there yet; use Claude Code or Claude Desktop.

To run MCP over HTTP as its own process instead of inside the web app (for example on
`http://localhost:8001/mcp`):

```sh
python -m app.mcp_server --http --port 8001
```

Put it behind HTTPS like the app if anything outside the machine uses it.

### Docker, on one machine

**Claude Code:**

```sh
claude mcp add vaundro -- docker compose -f /path/to/vaundro/docker-compose.yml exec -T -e VAUNDRO_TOKEN=vd_... api python -m app.mcp_server
```

**Claude Desktop** (`claude_desktop_config.json`, then restart Claude):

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

### Without Docker

Point the command at your virtualenv, `/path/to/vaundro/.venv/bin/vaundro-mcp`, with
`DATABASE_URL` and `VAUNDRO_TOKEN` set in `env`.

## 3. Try it

In Claude, check that the `vaundro` server is connected (`/mcp` in Claude Code; the tools icon
in Claude Desktop), then ask things like:

- *"What did people in the invoicing study say about bank connections? Quote them."*
- *"List the tags in the onboarding project with the most participants behind them."*
- *"Read the interview with the bakery owner and summarise what they pay for today."*

Claude asks before it runs a tool the first time, unless you allow the server's tools.

## When it doesn't work

| What you see | What to do |
|---|---|
| 401, or "invalid token" | The token was deleted or mistyped. Make a new read token |
| The server connects but finds no projects | The token's account isn't a member of any workspace, or the projects are private ones it isn't on |
| A workspace disappeared | Its owners now require two-factor sign-in. Turn it on for the token's account under Account |
| "Too many requests" on the hosted service | Each token can make as many API and MCP requests a minute as its plan allows (60, 120 or 300). Wait a minute |
| Claude Desktop shows the server as failed | Run the `command` from the config in a terminal to see its error. For `mcp-remote`, check that `npx` works and the address ends in `/mcp` |
| `/mcp` answers 404 | `MCP_HTTP` isn't `true` on the server, or the app wasn't restarted after setting it |

## Limits

- Read only: the assistant can't add highlights, tags or reports.
- Questions across projects and evidence checks are in the web app and the API, not in MCP.
- On the hosted service the MCP server is at `https://app.vaundro.com/mcp`.
  Each API token can make as many MCP and API requests a minute as its plan allows.
