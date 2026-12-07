# Ollama Incident Report Builder

Generate post-incident reports (postmortems) from an incident timeline and the git commits made during the incident window, using a local LLM via [Ollama](https://ollama.com). No data leaves your machine.

Use it from the **command line**, or connect it to an AI assistant or IDE (any MCP client) through its **MCP server**, built with [FastMCP](https://gofastmcp.com).

## How it works

```
 events CSV ──┐
              ├──► DuckDB ──► timeline + repo context ──► Ollama (local LLM) ──► Markdown report
 git commits ─┘                                    │
                                                   └──► Redis cache (optional)
```

1. **Ingest events:** incident events (alerts, deploys, chat messages, fixes) are loaded from a CSV into a local DuckDB database.
2. **Register the incident:** link it to a git repository, a branch and a time window.
3. **Ingest repository changes:** commits made in that window, and the files each one changed, are pulled with `git log` / `git show`.
4. **Generate:** the timeline and the repository changes are sent to a local Ollama model, which returns a structured report (summary, impact, root cause, contributing factors, action items). The report is rendered to Markdown, saved in DuckDB and written to `reports/<incident-id>.md`.

For the design, data model and reasoning behind it, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).


If Redis is running, generated reports are cached: running `generate` again with unchanged inputs skips the LLM call. Without Redis, everything still works; caching is just skipped.

## Requirements

- Python 3.10+
- Git (available on your `PATH`)
- [Ollama](https://ollama.com) running locally
- Redis (optional, for caching)

## Setup

### 1. Clone the repository

```bash
git clone https://github.com/sreenumr/ollama-incident-report-builder.git
cd ollama-incident-report-builder
```

### 2. Create a virtual environment and install dependencies

```bash
python -m venv .venv

# Windows
.\.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Install Ollama and pull a model

Install Ollama from <https://ollama.com>, then:

```bash
ollama serve                    # if not already running as a service
ollama pull qwen2.5-coder:3b
```

### 4. Start Redis (optional)

```bash
docker run -d -p 6379:6379 redis
```

## Quickstart

Run the commands from the project root. The repository ships with sample events in `data/sample_events.csv`.

```bash
# Create the database tables
python app/cli.py init

# Load incident events
python app/cli.py ingest data/sample_events.csv

# Link incident INC-1 to a repository, branch and time window
python app/cli.py register-incident INC-1 ../auth-service main "2026-02-01 14:00:00" "2026-02-01 15:00:00"

# Pull commits and changed files from that window
python app/cli.py ingest-repo INC-1

# Inspect the timeline
python app/cli.py timeline INC-1

# Generate the report
python app/cli.py generate INC-1
```

The report is written to `reports/INC-1.md`.

> Replace `../auth-service` with the path to any local git repository. Registering and ingesting a repository is optional: without it, the report is based on the event timeline alone.

## Commands

| Command | Description |
| --- | --- |
| `init` | Create the DuckDB tables (safe to re-run). |
| `ingest <csv-path>` | Load events from a CSV file. |
| `register-incident <id> <repo-path> <branch> <start> <end>` | Link an incident to a git repository, branch and time window. Re-registering an ID replaces it. |
| `ingest-repo <id>` | Store the commits (and their changed files) made on the branch within the incident window. |
| `timeline <id>` | Print the incident's events in time order. |
| `generate <id>` | Generate the report and write it to `reports/<id>.md`. |

Run `python app/cli.py --help` or `python app/cli.py <command> --help` for details.

## MCP server

`app/mcp_server.py` exposes the incident data and report generation as [MCP](https://modelcontextprotocol.io) tools, so an AI assistant can investigate incidents for you. For example: *"What happened in INC-1, and which commits look suspicious?"*

| Tool | Description |
| --- | --- |
| `list_incidents` | All incidents with event counts and, if registered, repository, branch and time window |
| `get_timeline` | An incident's events in time order |
| `get_repo_changes` | Commits and changed files in the incident window |
| `get_report` | The latest generated report |
| `generate_report` | Generate a report with the local LLM and save it to `reports/<id>.md` |

Data is loaded with the CLI (`ingest`, `register-incident`, `ingest-repo`); the MCP tools read it and generate reports. The server uses the same `incident.db` and `reports/` folder in the project root as the CLI, whichever directory the client starts it from.

### Connect an MCP client

The server uses the stdio transport: the client starts it as a process. Most MCP clients take a JSON configuration like this (use absolute paths):

```json
{
  "mcpServers": {
    "incident-reports": {
      "command": "/full/path/to/project/.venv/bin/python",
      "args": ["/full/path/to/project/app/mcp_server.py"],
      "env": { "OLLAMA_MODEL": "qwen2.5-coder:3b" }
    }
  }
}
```

On Windows, the Python path is `.venv\Scripts\python.exe`. Clients with a command-line setup take the same command and arguments.

> **Privacy:** the report is still written by your local Ollama model, but anything a tool returns (timelines, commits, reports) is sent to the AI assistant you connect. With a cloud-hosted assistant, that data leaves your machine.

> `generate_report` can take a minute or more on a small local model. If your client times out, run `python app/cli.py generate <id>` and then use `get_report`.

## Event CSV format

| Column | Example | Description |
| --- | --- | --- |
| `incident_id` | `INC-1` | Incident the event belongs to |
| `timestamp` | `2026-02-01 14:01:00` | When the event happened |
| `source` | `monitoring` | Where it came from (monitoring, deploy, chat, ...) |
| `author` | `alice` | Person or system that produced it |
| `event_type` | `alert` | Kind of event (alert, deploy, comment, fix, ...) |
| `content` | `High error rate detected` | Free-text description |

```csv
incident_id,timestamp,source,author,event_type,content
INC-1,2026-02-01 14:01:00,monitoring,system,alert,High error rate detected
INC-1,2026-02-01 14:03:00,deploy,ci,deploy,New version deployed
```

## Configuration

All settings are optional environment variables:

| Variable | Default | Description |
| --- | --- | --- |
| `OLLAMA_URL` | `http://localhost:11434/api/generate` | Ollama generate endpoint |
| `OLLAMA_MODEL` | `qwen2.5-coder:3b` | Model used to write the report |
| `REDIS_HOST` | `localhost` | Redis host for the report cache |
| `REDIS_PORT` | `6379` | Redis port |
| `INCIDENT_DB_PATH` | `incident.db` | DuckDB database file |

Example: `OLLAMA_MODEL=qwen3:8b python app/cli.py generate INC-1`

## Example report

```markdown
# Incident INC-1 Report

## Summary
High error rate following a new deployment, resolved by rollback.

## Impact
Users received HTTP 500 errors for about 20 minutes.

## Root Cause
...

## Factors
- New version deployed at 14:03
- ...

## Action Items
- ...
```

## Project structure

```
app/
  cli.py           # Typer CLI entry point
  mcp_server.py    # FastMCP server exposing incidents and reports as MCP tools
  db.py            # DuckDB connection and schema
  ingest.py        # CSV event ingestion
  timeline.py      # Timeline queries
  repo_context.py  # Git commit ingestion and repo context for the prompt
  llm.py           # Ollama call and JSON parsing
  schemas.py       # Pydantic report model
  render.py        # Markdown rendering
  cache.py         # Optional Redis cache
data/
  sample_events.csv
```

## Limitations

- Report quality depends on the model. Small local models can misattribute root causes, so always review a generated report before sharing it.
- Incident time windows are passed to `git log --since/--until` and interpreted in your local timezone.
- `ingest` and `ingest-repo` append rows: running them twice for the same incident creates duplicate events or commits.
