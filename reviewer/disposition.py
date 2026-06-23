# The feedback loop: record what the user did with each finding (kept / edited /
# discarded) to a tamper-evident chain, and expose the per-disposition quality
# weight. Deterministic, local-only (no LLM). This is the signal the learning
# loop reads back.

from __future__ import annotations

import time
from pathlib import Path

from reviewer.paths import DISPOSITIONS_LOG
from reviewer.provenance import chain_append, read_chain

KEPT, EDITED, DISCARDED = "kept", "edited", "discarded"

# Quality weight per disposition: shipped-as-is is a strong finding, a heavy edit
# is partial, discarded is a miss.
SCORE = {KEPT: 1.0, EDITED: 0.5, DISCARDED: 0.0}


def record(artifact, kind, disposition, path=DISPOSITIONS_LOG):
    # Append one disposition. Best-effort: a ledger failure never blocks a review.
    try:
        if disposition not in SCORE:
            return False
        chain_append(Path(path), {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "artifact": str(artifact),
            "kind": str(kind or "draft"),
            "disposition": disposition,
        })
        return True
    except Exception:
        return False


def read_dispositions(path=DISPOSITIONS_LOG):
    return read_chain(Path(path))
