"""Minimal LLM call for the bug pass — a direct Ollama request.

Intentionally tiny: a real heuristic router (model selection, circuit-breaker
failover, egress auditing) lives in the larger system this was extracted from;
here we keep just enough to run. It honors sensitive/prefer_cloud only to pick a
model, and returns "" on any failure so the reviewer degrades gracefully (the
deterministic Pass-1 secret scan never depends on this).

    sensitive / not prefer_cloud -> local model (stays on the machine)
    prefer_cloud                 -> the larger free cloud model
"""

from __future__ import annotations

import json
import urllib.request

OLLAMA_URL = "http://localhost:11434/api/chat"
LOCAL_MODEL = "qwen3.5:4b"
CLOUD_MODEL = "qwen3-coder:480b-cloud"


def query_llm(prompt, fmt="text", max_tokens=2000, sensitive=False,
              prefer_cloud=False):
    model = CLOUD_MODEL if (prefer_cloud and not sensitive) else LOCAL_MODEL
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "options": {"num_predict": max_tokens},
    }
    if fmt == "json":
        payload["format"] = "json"
    try:
        req = urllib.request.Request(
            OLLAMA_URL, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data.get("message", {}).get("content", "")
    except Exception:
        return ""
