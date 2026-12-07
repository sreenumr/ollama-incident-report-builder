"""MCP server exposing incident data and report generation as tools.

Run:  python app/mcp_server.py   (stdio transport, for any MCP client)
"""
import os
from fastmcp import FastMCP

#Resolve incident.db and reports/ from the project root, as the CLI does,
#whatever directory the MCP client launches the server from
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db import get_connection
from timeline import get_timeline as fetch_timeline
from repo_context import build_repo_context
from cli import create_report

mcp = FastMCP(
    "incident-report-builder",
    instructions=(
        "Tools for investigating production incidents. Start with list_incidents, "
        "inspect an incident with get_timeline and get_repo_changes, then use "
        "get_report or generate_report for the postmortem."
    ),
)

@mcp.tool
def list_incidents() -> list[dict]:
    """List all known incidents: their event count and, if registered, the repository, branch and time window."""
    conn = get_connection()
    try:
        rows = conn.execute("""
            WITH ids AS (
                SELECT incident_id FROM events
                UNION
                SELECT incident_id FROM incidents
            )
            SELECT ids.incident_id,
                   (SELECT COUNT(*) FROM events e WHERE e.incident_id = ids.incident_id),
                   i.repo_path, i.branch, i.start_time, i.end_time
            FROM ids LEFT JOIN incidents i ON i.incident_id = ids.incident_id
            ORDER BY ids.incident_id
        """).fetchall()
    finally:
        conn.close()

    return [
        {
            "incident_id": incident_id,
            "event_count": event_count,
            "registered": repo_path is not None,
            "repo_path": repo_path,
            "branch": branch,
            "start_time": str(start) if start else None,
            "end_time": str(end) if end else None,
        }
        for incident_id, event_count, repo_path, branch, start, end in rows
    ]

@mcp.tool
def get_timeline(incident_id: str) -> list[dict]:
    """Return the events of an incident (alerts, deploys, chat messages, fixes) in time order."""
    rows = fetch_timeline(incident_id)
    if not rows:
        raise ValueError(f"No events found for incident {incident_id}")
    return [
        {"timestamp": str(ts), "source": source, "author": author, "event_type": event_type, "content": content}
        for ts, source, author, event_type, content in rows
    ]

@mcp.tool
def get_repo_changes(incident_id: str) -> str:
    """Return the git commits (with changed files) made during the incident window. Requires the incident to have been registered and its repo ingested via the CLI."""
    return build_repo_context(incident_id)

@mcp.tool
def get_report(incident_id: str) -> str:
    """Return the most recently generated postmortem report (Markdown) for an incident."""
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT report_md FROM reports WHERE incident_id = ? ORDER BY created_at DESC LIMIT 1",
            (incident_id,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise ValueError(f"No report generated yet for incident {incident_id}; use generate_report")
    return row[0]

@mcp.tool
def generate_report(incident_id: str) -> dict:
    """Generate a postmortem report for an incident with the local LLM (can take a minute or more), save it to reports/<id>.md and return it."""
    path, md, cached = create_report(incident_id)
    return {"path": os.path.abspath(path), "cached": cached, "report": md}

if __name__ == "__main__":
    mcp.run()
