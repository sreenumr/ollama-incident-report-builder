# Architecture

This document describes what the Incident Report Builder does, how it is put together, and why it is designed the way it is. For setup and usage, see the [README](../README.md).

## 1. Purpose

After a production incident, an engineer usually writes a postmortem (also called an RCA, root cause analysis): what happened, who was affected, why it happened and what to do next. The raw material is scattered: monitoring alerts, deploy logs, chat messages, and the code changes that went out around the time of the incident. Putting it together by hand is slow.

This tool collects that material in one place and uses a **locally hosted LLM** to draft the postmortem. Running the model locally (via [Ollama](https://ollama.com)) means incident data, which is often sensitive, never leaves the machine when the tool is used from the CLI.

**What it is:** a deterministic pipeline with a single LLM step. The code decides what data to collect and how to build the prompt. The LLM only writes the report.

**What it is not:** an autonomous agent. The local model does not choose actions, call tools or iterate. However, the tool can be *driven by* an agent: its MCP server (section 6) lets an AI assistant decide which incident data to look at and when to generate a report.

## 2. High-level design

```mermaid
flowchart LR
    CSV[Events CSV] -->|ingest| DB[(DuckDB<br/>incident.db)]
    GIT[Git repository] -->|ingest-repo<br/>git log / git show| DB
    REG[register-incident] --> DB

    DB -->|timeline query| CTX[Prompt builder]
    DB -->|commits + files| CTX
    CTX -->|cache lookup| CACHE[(Redis<br/>optional)]
    CTX -->|prompt| LLM[Ollama<br/>local LLM]
    LLM -->|JSON| VAL[Pydantic validation]
    VAL --> MD[Markdown renderer]
    MD --> OUT[reports/&lt;id&gt;.md]
    MD --> DB
    MD --> CACHE
```

The tool has two interfaces over the same code and database: a command-line application ([Typer](https://typer.tiangolo.com)) and an MCP server ([FastMCP](https://gofastmcp.com), see section 6). Each CLI command is one stage of the workflow, and DuckDB holds the state between commands.

| Stage | Command | Reads | Writes |
| --- | --- | --- | --- |
| Setup | `init` | — | Database tables |
| Collect events | `ingest <csv>` | CSV file | `events` |
| Define incident | `register-incident ...` | Arguments | `incidents` |
| Collect code changes | `ingest-repo <id>` | `incidents`, git | `commits`, `commit_files` |
| Inspect | `timeline <id>` | `events` | stdout |
| Generate | `generate <id>` | `events`, `commits`, `commit_files` | `reports`, `reports/<id>.md`, cache |

## 3. Components

| Module | Responsibility |
| --- | --- |
| `app/cli.py` | CLI entry point; one function per command. `create_report()` holds the report-generation flow, shared with the MCP server |
| `app/mcp_server.py` | FastMCP server exposing incident data and report generation as MCP tools |
| `app/db.py` | DuckDB connection and schema creation |
| `app/ingest.py` | Loads event rows from a CSV (pandas) into `events` |
| `app/timeline.py` | Returns an incident's events in time order |
| `app/repo_context.py` | Runs `git log` / `git show` for the incident window and stores commits; builds the "Repository Changes" text for the prompt |
| `app/llm.py` | Builds the prompt, calls Ollama's `/api/generate` endpoint, parses the JSON reply |
| `app/schemas.py` | `Report` Pydantic model: the contract between the LLM and the rest of the code |
| `app/render.py` | Converts a `Report` into Markdown |
| `app/cache.py` | Optional Redis cache for finished reports |

The modules are small and each has one job, so any part (input source, LLM provider, output format) can be replaced without touching the others.

## 4. Data model

All data lives in a single DuckDB file (`incident.db` by default).

```mermaid
erDiagram
    incidents ||--o{ events : "incident_id"
    incidents ||--o{ commits : "incident_id"
    incidents ||--o{ reports : "incident_id"
    commits ||--o{ commit_files : "hash = commit_hash"

    incidents {
        VARCHAR incident_id PK
        VARCHAR repo_path
        VARCHAR branch
        TIMESTAMP start_time
        TIMESTAMP end_time
    }
    events {
        VARCHAR id
        VARCHAR incident_id
        TIMESTAMP timestamp
        VARCHAR source
        VARCHAR author
        VARCHAR event_type
        VARCHAR content
    }
    commits {
        VARCHAR hash
        VARCHAR incident_id
        VARCHAR author
        TIMESTAMP timestamp
        VARCHAR message
    }
    commit_files {
        VARCHAR commit_hash
        VARCHAR file_path
    }
    reports {
        VARCHAR id
        VARCHAR incident_id
        TIMESTAMP created_at
        VARCHAR report_md
    }
```

The relationships are logical only: apart from the `incidents` primary key, the database does not enforce them. Events can be ingested for an incident that has not been registered; registration is only needed for repository context. Commit timestamps are stored in UTC.

## 5. Report generation flow

```mermaid
sequenceDiagram
    actor User
    participant CLI as cli.py
    participant DB as DuckDB
    participant Cache as Redis (optional)
    participant LLM as Ollama

    User->>CLI: generate INC-1
    CLI->>DB: events for INC-1, ordered by time
    alt no events
        CLI-->>User: "No events found" (exit 1)
    end
    CLI->>DB: commits + changed files for INC-1
    CLI->>CLI: build prompt input (timeline + repo context)
    CLI->>Cache: get(incident:INC-1:sha256(input))
    alt cache hit
        Cache-->>CLI: Markdown report
    else cache miss or Redis unavailable
        CLI->>LLM: prompt, format=json
        LLM-->>CLI: JSON
        CLI->>CLI: validate with Report model, render Markdown
        CLI->>Cache: set (TTL 1 hour)
        CLI->>DB: insert into reports
    end
    CLI->>CLI: write reports/INC-1.md
    CLI-->>User: path to report
```

### Prompt input

Each event becomes one line:

```
2026-02-01 14:03:00 [deploy] ci (deploy): New version deployed
```

followed by a "Repository Changes" section listing each commit's short hash, message and changed files. The prompt tells the model to act as a senior DevOps engineer, to use only the provided data, and to connect code changes to the observed errors when relevant.

### Structured output

The model must return JSON with exactly these fields:

| Field | Type |
| --- | --- |
| `summary` | string |
| `impact` | string |
| `root_cause` | string |
| `factors` | list of strings |
| `action_items` | list of strings |

Two safeguards keep this reliable:

1. **Ollama JSON mode** (`"format": "json"`) constrains the model to produce valid JSON.
2. **Pydantic validation** (`Report(**parsed)`) rejects JSON with missing fields or wrong types, so a malformed answer fails loudly instead of producing a broken report.

Keeping the LLM's output as structured data, and rendering Markdown in code, means the report layout is always consistent and could be rendered to other formats (HTML, Confluence, etc.) without changing the prompt.

### Caching

The cache key is `incident:<id>:<sha256 of timeline + repo context>`. If the incident's data changes, the hash changes and a new report is generated. Entries expire after one hour. If Redis is not reachable, the cache is skipped and generation proceeds normally.

## 6. MCP interface

`app/mcp_server.py` is a [FastMCP](https://gofastmcp.com) server that exposes the project to AI assistants over the [Model Context Protocol](https://modelcontextprotocol.io) (stdio transport). It is a thin layer: every tool calls the same functions as the CLI.

```mermaid
flowchart LR
    AI[AI assistant or IDE<br/>any MCP client] <-->|MCP over stdio| SRV[mcp_server.py]
    SRV --> TL[timeline.py]
    SRV --> RC[repo_context.py]
    SRV -->|create_report| GEN[report generation<br/>same flow as CLI]
    TL --> DB[(DuckDB)]
    RC --> DB
    GEN --> DB
    GEN --> LLM[Ollama]
```

| Tool | Backed by | Returns |
| --- | --- | --- |
| `list_incidents` | SQL over `events` and `incidents` | Incident IDs, event counts, registration details |
| `get_timeline` | `timeline.get_timeline` | Events as structured records |
| `get_repo_changes` | `repo_context.build_repo_context` | Commit and file summary text |
| `get_report` | `reports` table | Latest report Markdown |
| `generate_report` | `cli.create_report` | Report Markdown, file path, whether it came from cache |

**Division of work.** Loading data (CSV, git) stays in the CLI; the MCP tools are for reading data and generating reports. The assistant decides which tools to call and in what order, for example reading the timeline, checking the commits, then generating or fetching the report, so the investigation becomes an agent loop with this project as its toolset. The report itself is still written by the local Ollama model.

**Implementation notes.**
- The server changes its working directory to the project root on start-up, so `incident.db` and `reports/` resolve the same way as for the CLI, wherever the client launches it.
- With stdio transport, stdout carries the protocol, so diagnostic messages (for example "Redis unavailable") go to stderr.
- Errors such as an unknown incident are raised as exceptions, which FastMCP returns to the client as tool errors.

**Privacy.** Whatever a tool returns is sent to the connected assistant. If that assistant runs on a hosted model, incident data leaves the machine, unlike CLI-only use.

## 7. Design decisions

| Decision | Rationale | Trade-off |
| --- | --- | --- |
| **Local LLM via Ollama** | Incident data can contain customer details, internal hostnames and code; nothing is sent to a third party. No API costs. | Small local models are less accurate than large hosted ones; output needs human review. |
| **DuckDB** | Embedded: a single file, no server to run. Plain SQL for ordering and joining events and commits. Keeps state between CLI commands and a history of reports. | DuckDB is optimised for analytics; SQLite would fit this row-by-row workload equally well. |
| **Redis cache** | LLM calls take seconds to minutes; re-running `generate` on unchanged data should be instant. | Needs a separate server. For a single-user local tool, a cache table in DuckDB would be simpler. Redis is optional for this reason. |
| **Structured JSON + Pydantic** | Predictable report sections; failures are detected rather than silently producing bad output. | The model can still produce valid JSON with wrong content; validation checks shape, not truth. |
| **Git as a context source** | Many incidents are caused by a recent change; giving the model the commits and files changed in the incident window lets it link symptoms to causes. | Only commit messages and file names are included, not diffs, to keep the prompt small. |
| **MCP server alongside the CLI** | Lets AI assistants query incidents and trigger reports with no extra integration code; FastMCP builds tool schemas from type hints and docstrings. Reuses the existing functions, so there is one implementation. | Tool output goes to whichever assistant is connected; long LLM calls can hit client timeouts. |
| **CLI with separate stages** | Each stage can be run, inspected (`timeline`) and repeated independently. | More commands to run than a single "do everything" command. |

## 8. Configuration

Settings are read from environment variables, with defaults for local use:

| Variable | Default | Used by |
| --- | --- | --- |
| `OLLAMA_URL` | `http://localhost:11434/api/generate` | `llm.py` |
| `OLLAMA_MODEL` | `qwen2.5-coder:3b` | `llm.py` |
| `REDIS_HOST` / `REDIS_PORT` | `localhost` / `6379` | `cache.py` |
| `INCIDENT_DB_PATH` | `incident.db` | `db.py` |

Switching to another Ollama model or server needs only these variables. Switching to a different LLM provider (for example an OpenAI-compatible API) means changing `generate_report` in `llm.py`, since the request format and JSON mode are Ollama-specific. No other module depends on the provider.

## 9. Limitations

- **Accuracy:** the report is a draft. Small models can misattribute root causes, especially when unrelated commits fall inside the incident window.
- **Input formats:** events must be in the six-column CSV format. There is no direct integration with ticketing or alerting systems yet.
- **Duplicates:** `ingest` and `ingest-repo` append rows; running them twice duplicates data.
- **Cache key:** the key does not include the model name, so changing `OLLAMA_MODEL` within an hour can return the previous model's cached report.
- **Time zones:** incident windows are passed to `git log --since/--until`, which interprets them in the machine's local time zone.
- **MCP timeouts:** `generate_report` can take longer than some MCP clients wait for a tool call.
- **No timeline section:** the timeline is sent to the LLM but not reproduced in the generated report.

## 10. Possible extensions

- Importers for ticketing and alerting platforms (e.g. Jira CSV export or REST API).
- A timeline section in the generated report.
- Support for any OpenAI-compatible LLM endpoint.
- MCP tools for loading data (ingesting CSVs and repositories), not just reading it.
- Automated tests and CI.
