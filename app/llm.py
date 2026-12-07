import os
import json
import requests
from schemas import Report

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434/api/generate")
MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:3b")

def generate_report(incident_data : str) -> Report:

    prompt = f"""
        You are a senior DevOps Engineer writing a post-incident report.

        Given this incident timeline, produce a JSON object with EXACTLY these fields:
        - summary (string)
        - impact (string)
        - root_cause (string)
        - factors (array of strings)
        - action_items (array of strings)

        Rules:
        - Base everything strictly on the provided timeline.
        - Do not invent facts.
        - Do not include any text outside the JSON.
        - Do not wrap in markdown.

        Incident data (timeline and any repository changes in the incident window):
    {incident_data}

        If code changes are mentioned in the incident data,
        include them explicitly in the root_cause section when relevant.
        Explain how the change relates to the observed errors.
    """

    payload = {
        "model": MODEL,
        "prompt": prompt,
        "stream": False,
        #Ask Ollama to constrain the output to valid JSON
        "format": "json",
    }

    resp = requests.post(OLLAMA_URL, json=payload, timeout=300)
    resp.raise_for_status()

    data = resp.json()

    raw = data.get("response", "").strip()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"LLM did not return valid JSON:\n{raw}") from e

    return Report(**parsed)
