import subprocess
from datetime import datetime, timezone
from db import get_connection

def ingest_repo_context(incident_id:str):
    conn = get_connection()
    try:
        _ingest_commits(conn, incident_id)
    finally:
        conn.close()

def _ingest_commits(conn, incident_id:str):
    incident = conn.execute(
        "SELECT repo_path, branch, start_time, end_time FROM incidents WHERE incident_id = ?",
        (incident_id,)
    ).fetchone()

    if not incident:
        raise ValueError(f"Incident {incident_id} Not Registered")

    repo_path,branch,start_time,end_time = incident

    #cmd to get commits
    cmd =[
        "git",
        "-C",
        repo_path,
        "log",
        f"--since={start_time}",
        f"--until={end_time}",
        "--pretty=format:%H|%an|%at|%s",
        branch
    ]

    result = subprocess.run(cmd,capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"git log failed for {repo_path} ({branch}):\n{result.stderr.strip()}")
    lines = result.stdout.splitlines()

    for line in lines:
        parts = line.split("|", 3)
        if len(parts) !=4:
            continue

        commit_hash,author,unix_ts,message = parts
        #Store as naive UTC, since the commits.timestamp column is TIMESTAMP (no timezone)
        timestamp = datetime.fromtimestamp(int(unix_ts), tz=timezone.utc).replace(tzinfo=None)
        conn.execute("INSERT INTO commits VALUES (?,?,?,?,?)",(commit_hash,incident_id,author,timestamp,message))

        #Changed files for this incident
        files_cmd = [
            "git",
            "-C",
            repo_path,
            "show",
            "--name-only",
            "--pretty=",
            commit_hash,
        ]

        files_result = subprocess.run(files_cmd, capture_output=True, text=True)
        if files_result.returncode != 0:
            raise RuntimeError(f"git show failed for commit {commit_hash}:\n{files_result.stderr.strip()}")
        for file in files_result.stdout.splitlines():
            if file.strip():
                conn.execute(
                    "INSERT INTO commit_files VALUES (?,?)",(commit_hash, file.strip())
                )

def build_repo_context(incident_id: str) -> str:
    con = get_connection()

    commits = con.execute(
        "SELECT hash, message FROM commits WHERE incident_id = ?",
        (incident_id,)
    ).fetchall()

    if not commits:
        con.close()
        return "No repository changes detected in incident window."

    context_lines = []

    for commit_hash, message in commits:
        files = con.execute(
            "SELECT file_path FROM commit_files WHERE commit_hash = ?",
            (commit_hash,)
        ).fetchall()

        file_list = [f[0] for f in files]

        context_lines.append(
            f"Commit {commit_hash[:7]}: {message}\n"
            f"Files changed: {', '.join(file_list) if file_list else 'None'}"
        )

    con.close()

    return "Repository Changes:\n\n" + "\n\n".join(context_lines)