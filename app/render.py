from schemas import Report

def render_markdown(report : Report, incident_id : str) -> str:
    md = f"# Incident {incident_id} Report\n\n"
    md += f"## Summary\n{report.summary}\n\n"
    md += f"## Impact\n{report.impact}\n\n"
    md += f"## Root Cause\n{report.root_cause}\n\n"

    md += "## Factors\n"
    for f in report.factors:
        md += f"- {f}\n"

    md += "\n## Action Items\n"
    for a in report.action_items:
        md += f"- {a}\n"

    return md
