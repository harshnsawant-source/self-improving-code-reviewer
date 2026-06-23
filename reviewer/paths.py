from pathlib import Path

# Repo-local runtime state (gitignored). The reviewer never writes anywhere else.
BASE_DIR = Path(__file__).resolve().parents[1]
RUNTIME = BASE_DIR / "runtime"

# Per-finding human verdicts (kept/edited/discarded), a tamper-evident chain.
DISPOSITIONS_LOG = RUNTIME / "dispositions.jsonl"

# The calibration-variant archive + per-run receipts, a tamper-evident chain.
VARIANT_ARCHIVE_LOG = RUNTIME / "variants.jsonl"
