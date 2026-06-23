# Reviewer-v2: read the review-finding disposition history back into a soft-steer
# prompt nudge for the bug pass. Pure, deterministic, local-only (no LLM, no
# network); never raises. Aggregates ONLY by finding-kind so nothing private
# (file paths, finding messages, code) can reach the model — safe even under
# --cloud. Cold-start / sparse data => empty nudge => reviewer behaves as v1.

from __future__ import annotations

from pathlib import Path

from reviewer.paths import DISPOSITIONS_LOG
from reviewer.disposition import SCORE
from reviewer.provenance import read_chain

REVIEW_FINDING = "review-finding"

MIN_N = 3        # min ratings for a finding-kind before it is judged
VALUED = 0.6     # acceptance >= VALUED -> the user values this kind
NOISY = 0.34     # acceptance <= NOISY  -> the user usually discards this kind


def _finding_kind(artifact) -> str:
    # artifact is "file:line:findingkind"; take the segment after the LAST ":"
    # so colon-bearing paths (e.g. "C:/x.py:42:bug") don't corrupt it. Return
    # "" for a malformed artifact (no ":") so it is skipped, never treated as a
    # kind and never leaked into the nudge.
    s = str(artifact or "")
    if ":" not in s:
        return ""
    return s.rsplit(":", 1)[1].strip()


def finding_prefs(path=DISPOSITIONS_LOG) -> dict:
    # {findingkind: {"acceptance": float, "n": int}} over review-finding records.
    try:
        recs = read_chain(Path(path))
    except Exception:
        return {}
    buckets: dict[str, list[float]] = {}
    for r in recs:
        if r.get("kind") != REVIEW_FINDING:
            continue
        kind = _finding_kind(r.get("artifact"))
        if not kind:
            continue
        score = SCORE.get(r.get("disposition"))
        if score is None:
            continue
        buckets.setdefault(kind, []).append(score)
    return {k: {"acceptance": sum(v) / len(v), "n": len(v)}
            for k, v in buckets.items()}


def prompt_nudge(prefs, min_n=MIN_N, valued=VALUED, noisy=NOISY) -> str:
    # One-line soft-steer nudge. "" when no kind reaches min_n in either bucket.
    # Output is finding-kind names + fixed framing only (privacy-safe). The
    # valued/noisy thresholds default to the module constants; reviewer-v3 passes
    # the active variant's calibration here.
    try:
        valued_kinds, noisy_kinds = [], []
        for kind, stat in sorted(prefs.items()):
            if stat["n"] < min_n:
                continue
            if stat["acceptance"] >= valued:
                valued_kinds.append(kind)
            elif stat["acceptance"] <= noisy:
                noisy_kinds.append(kind)
        parts = []
        if valued_kinds:
            parts.append("you value " + ", ".join(valued_kinds))
        if noisy_kinds:
            parts.append("you often discard " + ", ".join(noisy_kinds) + " as noise")
        return "; ".join(parts)
    except Exception:
        return ""
