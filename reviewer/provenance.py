# Provenance spine: a generic, tamper-evident hash chain over an append-only
# JSONL log.
#
# Each entry carries seq + prev + hash, where hash = sha256 of the entry's
# canonical form (every field except `hash` itself, deterministically
# serialized). verify_chain() walks the log and proves no record was edited,
# deleted, reordered, or inserted.
#
# Pure: no LLM, no network, stdlib only. Honest threat model: tamper-EVIDENT
# against partial edits; a full rewrite needs an external anchor; single-appender
# assumed.

from __future__ import annotations

import hashlib
import json
from pathlib import Path

# prev-hash of the first entry in a chain.
GENESIS = "0" * 64


def _canonical(entry: dict) -> str:
    # Deterministic serialization of everything EXCEPT the stored hash.
    body = {k: entry[k] for k in entry if k != "hash"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"))


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_chain(path) -> list:
    # Lenient read for display/count: skips blank/corrupt lines. Do NOT use for
    # integrity decisions — use verify_chain (which treats corruption as a break).
    path = Path(path)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def chain_head(path) -> str:
    entries = read_chain(path)
    return entries[-1].get("hash", GENESIS) if entries else GENESIS


def chain_append(path, payload: dict) -> dict:
    # Append `payload` as the next link. Adds seq + prev + hash. Raises on IO
    # failure so callers can choose best-effort vs fail-closed. Single-appender
    # assumed.
    path = Path(path)
    entries = read_chain(path)
    entry = dict(payload)
    entry["seq"] = len(entries)
    entry["prev"] = entries[-1]["hash"] if entries else GENESIS
    entry["hash"] = _digest(_canonical(entry))
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    return entry


def verify_chain(path):
    # Strict integrity walk. Returns (ok, broken_at, reason). broken_at is the
    # 0-based line/seq index of the first violation, or None when intact.
    # An empty/missing log is vacuously intact.
    path = Path(path)
    if not path.exists():
        return (True, None, "empty")
    raw = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not raw:
        return (True, None, "empty")

    prev = GENESIS
    for i, line in enumerate(raw):
        try:
            entry = json.loads(line)
        except Exception:
            return (False, i, f"unparseable record at position {i}")

        if entry.get("seq") != i:
            return (False, i,
                    f"seq mismatch at {i} (got {entry.get('seq')}) - "
                    f"record deleted, inserted, or reordered")

        if entry.get("prev") != prev:
            return (False, i, f"prev-link mismatch at {i} - chain broken")

        stored = entry.get("hash")
        if stored != _digest(_canonical(entry)):
            return (False, i, f"hash mismatch at {i} - record was altered")

        prev = stored

    return (True, None, "ok")
