# Reviewer-v3: an open-ended archive of calibration-threshold VARIANTS for the
# code reviewer's bug pass. DGM-inspired (Sakana / Clune, arXiv:2505.22954):
# variants are selected by score_child_prop and scored by a gaming-resistant
# acceptance x coverage fitness so a variant cannot win by going silent. Pure,
# deterministic, local-only (no LLM, no network); read path never raises; the
# writer is best-effort. Auto-selection is DORMANT until ACTIVATION_N real
# ratings exist — same discipline as reviewer-v2.

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from pathlib import Path

from reviewer.paths import DISPOSITIONS_LOG, VARIANT_ARCHIVE_LOG
from reviewer.disposition import SCORE
from reviewer.provenance import chain_append, read_chain
from reviewer.review_prefs import REVIEW_FINDING

# The archive root — byte-identical to reviewer-v2's hardcoded constants.
GENESIS = {"valued": 0.6, "noisy": 0.34, "min_n": 3}

STEP = 0.05            # mutation neighbor size for valued/noisy (min_n: +/-1)

_FIELDS = ("valued", "noisy", "min_n")


def genome_id(genome) -> str:
    # 12-hex stable hash over exactly the 3 genome fields (order-independent).
    try:
        body = {"valued": round(float(genome["valued"]), 2),
                "noisy": round(float(genome["noisy"]), 2),
                "min_n": int(genome["min_n"])}
        canon = json.dumps(body, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:12]
    except Exception:
        return ""


def _clamp(g) -> dict:
    g["valued"] = round(min(1.0, max(0.0, g["valued"])), 2)
    g["noisy"] = round(min(1.0, max(0.0, g["noisy"])), 2)
    g["min_n"] = max(1, int(g["min_n"]))
    if g["noisy"] >= g["valued"]:                       # preserve ordering
        g["noisy"] = round(max(0.0, g["valued"] - STEP), 2)
    return g


def _tuple(g):
    return (g["valued"], g["noisy"], g["min_n"])


def mutate(genome, salt) -> dict:
    # A deterministic neighbor genome, seeded off `salt`, guaranteed != parent.
    try:
        parent = {"valued": float(genome["valued"]),
                  "noisy": float(genome["noisy"]),
                  "min_n": int(genome["min_n"])}
    except Exception:
        parent = dict(GENESIS)
    h = int(hashlib.sha256(str(salt).encode("utf-8")).hexdigest(), 16)
    order = [_FIELDS[(h + i) % 3] for i in range(3)]    # deterministic field order
    direction = 1 if (h >> 2) & 1 else -1
    for field in order:                                 # first field that moves
        for d in (direction, -direction):
            g = dict(parent)
            if field == "min_n":
                g["min_n"] = max(1, g["min_n"] + d)
            else:
                g[field] = round(g[field] + d * STEP, 2)
            g = _clamp(g)
            if _tuple(g) != _tuple(parent):
                return g
    return _clamp(dict(parent))                          # degenerate fallback


VARIANT = "variant"
REVIEW_RUN = "review-run"


def _suppressed(path) -> bool:
    # Under TESTING (set by run_tests.py), the battery exercises review() which
    # would flood the real archive with throwaway receipts. Suppress writes to
    # the DEFAULT real log only; explicit paths (unit-test temp logs) write.
    return bool(os.environ.get("REVIEWER_TESTING")) and Path(path) == Path(VARIANT_ARCHIVE_LOG)


def record_variant(genome, parent_id, path=VARIANT_ARCHIVE_LOG) -> bool:
    # Best-effort: register a variant in the archive. Never blocks a review.
    if _suppressed(path):
        return False
    try:
        g = {"valued": round(float(genome["valued"]), 2),
             "noisy": round(float(genome["noisy"]), 2),
             "min_n": int(genome["min_n"])}
        chain_append(Path(path), {
            "kind": VARIANT,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "id": genome_id(g),
            "genome": g,
            "parent_id": (str(parent_id) if parent_id else None),
        })
        return True
    except Exception:
        return False


def record_run(variant_id, artifacts, path=VARIANT_ARCHIVE_LOG) -> bool:
    # Best-effort: the receipt linking a review run to the variant that drove it.
    if _suppressed(path):
        return False
    try:
        chain_append(Path(path), {
            "kind": REVIEW_RUN,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "variant_id": str(variant_id),
            "artifacts": [str(a) for a in (artifacts or [])],
        })
        return True
    except Exception:
        return False


def load_variants(path=VARIANT_ARCHIVE_LOG) -> list:
    try:
        return [r for r in read_chain(Path(path)) if r.get("kind") == VARIANT]
    except Exception:
        return []


def load_receipts(path=VARIANT_ARCHIVE_LOG) -> list:
    try:
        return [r for r in read_chain(Path(path)) if r.get("kind") == REVIEW_RUN]
    except Exception:
        return []


MIN_RATINGS = 3        # per-variant floor: below it a variant is not yet judged


def _runs_for(variant_id, receipts):
    return [r for r in receipts if r.get("variant_id") == variant_id]


def baseline_volume(receipts) -> float:
    # The no-nudge reference: mean findings/run over genesis receipts; 1.0 when
    # there are none yet (=> coverage neutral, never divide-by-zero).
    runs = _runs_for(genome_id(GENESIS), receipts)
    if not runs:
        return 1.0
    return sum(len(r.get("artifacts") or []) for r in runs) / len(runs)


def acceptance(variant_id, receipts, dispositions):
    # (mean SCORE, n) over the review-finding ratings of this variant's findings.
    arts = set()
    for r in _runs_for(variant_id, receipts):
        for a in (r.get("artifacts") or []):
            arts.add(a)
    scores = []
    for d in dispositions or []:
        if d.get("kind") == REVIEW_FINDING and d.get("artifact") in arts:
            s = SCORE.get(d.get("disposition"))
            if s is not None:
                scores.append(s)
    if not scores:
        return (None, 0)
    return (sum(scores) / len(scores), len(scores))


def coverage(variant_id, receipts, baseline_vol) -> float:
    runs = _runs_for(variant_id, receipts)
    if not runs or baseline_vol <= 0:
        return 1.0
    vol = sum(len(r.get("artifacts") or []) for r in runs) / len(runs)
    return min(1.0, vol / baseline_vol)


def fitness(variant_id, receipts, dispositions, baseline_vol,
            min_ratings=MIN_RATINGS):
    # acceptance x coverage. None below min_ratings (not yet judged). Suppression
    # collapses coverage; flooding collapses acceptance.
    try:
        acc, n = acceptance(variant_id, receipts, dispositions)
        if acc is None or n < min_ratings:
            return None
        return acc * coverage(variant_id, receipts, baseline_vol)
    except Exception:
        return None


def child_counts(variants) -> dict:
    counts: dict[str, int] = {}
    for v in variants or []:
        p = v.get("parent_id")
        if p:
            counts[p] = counts.get(p, 0) + 1
    return counts


def _sigmoid(x):
    return 1.0 / (1.0 + math.exp(-10.0 * (x - 0.5)))


def selection_weights(variants, fitnesses, counts) -> dict:
    # DGM score_child_prop: w(v) = sigmoid(fitness) * 1/(1+children), normalized.
    raw = {}
    for v in variants or []:
        vid = v.get("id")
        f = (fitnesses or {}).get(vid)
        if f is None:
            continue
        raw[vid] = _sigmoid(f) * (1.0 / (1.0 + counts.get(vid, 0)))
    total = sum(raw.values())
    if total <= 0:
        return {}
    return {k: w / total for k, w in raw.items()}


ACTIVATION_N = 20      # total review-finding ratings before live selection turns on


def _total_ratings(dispositions) -> int:
    return sum(1 for d in (dispositions or [])
               if d.get("kind") == REVIEW_FINDING
               and SCORE.get(d.get("disposition")) is not None)


def select_variant(path=VARIANT_ARCHIVE_LOG,
                   dispositions_path=DISPOSITIONS_LOG) -> dict:
    # DORMANT until ACTIVATION_N real ratings exist -> genesis (== reviewer-v2).
    # The live branch below is built + tested but only reached past the gate;
    # it exploits the highest-weight judged variant. Mutation / record_variant
    # (proposing NEW variants) stay unwired until the "turn it on" slice.
    try:
        dispositions = read_chain(Path(dispositions_path))
    except Exception:
        dispositions = []
    if _total_ratings(dispositions) < ACTIVATION_N:
        return dict(GENESIS)

    # Live branch — wrapped so the read-path never-raises contract holds even on
    # a corrupt archive; any failure falls back to genesis.
    try:
        variants = load_variants(path)
        receipts = load_receipts(path)
        candidates = [v for v in variants if v.get("id") != genome_id(GENESIS)]
        if not candidates:
            return dict(GENESIS)

        bvol = baseline_volume(receipts)
        fits = {v["id"]: fitness(v["id"], receipts, dispositions, bvol)
                for v in candidates}
        weights = selection_weights(candidates, fits, child_counts(variants))
        if not weights:
            return dict(GENESIS)

        best_id = max(weights, key=weights.get)
        for v in candidates:
            if v.get("id") == best_id:
                g = v.get("genome") or {}
                return {"valued": g.get("valued", GENESIS["valued"]),
                        "noisy": g.get("noisy", GENESIS["noisy"]),
                        "min_n": g.get("min_n", GENESIS["min_n"])}
        return dict(GENESIS)
    except Exception:
        return dict(GENESIS)
