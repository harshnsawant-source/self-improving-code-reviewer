"""Pass 1 of the code reviewer: deterministic secrets / privacy scanner.

This is the privacy promise made concrete. It scans a unified diff for secrets
and credential files BEFORE anything leaves the machine, using only the Python
standard library — no I/O, no network, no LLM. Being deterministic and fully
local is the point: the scan that protects your secrets must not itself depend
on (or leak to) a remote service.

Public API:
    scan_diff(diff_text) -> list[Finding]
where a Finding is a dict:
    {"file": str, "line": int, "kind": str, "severity": "BLOCK",
     "message": str, "snippet": str}

Every secret is REDACTED in `snippet` (first 4 + last 4 chars, middle elided);
the full secret value is never placed in a finding, so findings are safe to
print and log.
"""

from __future__ import annotations

import math
import re

BLOCK = "BLOCK"


# --- detectors -------------------------------------------------------------
# Each entry: (kind, message, compiled regex). The matched secret is taken from
# group "secret" when present, else the whole match.
_DETECTORS = [
    ("aws-access-key", "AWS access key id detected",
     re.compile(r"(?P<secret>AKIA[0-9A-Z]{16})")),
    # Stripe-style prefixed keys. Long-prefix variants need only a short body;
    # the bare sk_/sk- prefixes are ambiguous (match identifiers), so they
    # require a long key-like body to fire.
    ("api-key", "Prefixed API key detected",
     re.compile(r"(?P<secret>(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{10,})")),
    ("api-key", "Prefixed API key detected",
     re.compile(r"(?P<secret>sk[_-][A-Za-z0-9]{20,})")),
    ("github-token", "GitHub token detected",
     re.compile(r"(?P<secret>(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("slack-token", "Slack token detected",
     re.compile(r"(?P<secret>xox[baprs]-[A-Za-z0-9-]{8,})")),
    ("google-api-key", "Google API key detected",
     re.compile(r"(?P<secret>AIza[0-9A-Za-z\-_]{35})")),
]

_PRIVATE_KEY_RE = re.compile(r"-----BEGIN[A-Z ]*PRIVATE KEY-----")

# name = "value" | name: value  where the name looks like a credential.
_GENERIC_SECRET_RE = re.compile(
    r"(?P<name>password|passwd|secret|token|api[_-]?key|access[_-]?key)"
    r"\s*[=:]\s*"
    r"(?P<secret>\"[^\"]{6,}\"|'[^']{6,}'|[^\s'\"]{6,})",
    re.IGNORECASE,
)

# Quoted string literals long enough to plausibly be an embedded secret.
_STRING_LITERAL_RE = re.compile(r"(['\"])(?P<value>[^'\"]{32,})\1")
# A base64/hex-ish charset gate (also rejects anything with spaces/prose).
_B64ISH_RE = re.compile(r"^[A-Za-z0-9+/=_-]+$")
# Pure hex maxes out at 4.0 bits/char, so an entropy threshold can't catch it —
# treat a long hex run (digest / key) as secret-like outright.
_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")
_CLASS_RES = [re.compile(r"[a-z]"), re.compile(r"[A-Z]"),
              re.compile(r"[0-9]"), re.compile(r"[+/=_-]")]
_ENTROPY_THRESHOLD = 4.0


def _looks_secret(value: str) -> bool:
    """Heuristic: does a long string literal look like an embedded secret?

    Charset-aware rather than entropy-only — pure-hex digests are flagged
    outright, base64-ish blobs need >=3 character classes AND high entropy, and
    long single-class identifiers (e.g. snake_case names) are NOT flagged.
    """
    if len(value) < 32 or not _B64ISH_RE.match(value):
        return False
    if _HEX_RE.match(value):
        return True
    classes = sum(bool(rx.search(value)) for rx in _CLASS_RES)
    return classes >= 3 and _shannon_entropy(value) >= _ENTROPY_THRESHOLD

# Credential files matched on the new-file path (basename).
_CREDENTIAL_FILE_RES = [
    re.compile(r"^\.env$"),
    re.compile(r"^\.env\..+$"),
    re.compile(r".+\.pem$"),
    re.compile(r"^id_rsa$"),
    re.compile(r".+_rsa$"),
    re.compile(r".*credentials.*\.json$", re.IGNORECASE),
]

# +c[,d] of a hunk header; the count is optional (single-line hunks omit it).
_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(?P<new>\d+)(?:,\d+)? @@")

# Specificity ranking (lower = more specific). A single secret can trip several
# detectors; _dedupe keeps only the most specific finding per secret.
_SPECIFICITY_RANK = {
    "aws-access-key": 0, "github-token": 1, "slack-token": 2,
    "google-api-key": 3, "api-key": 4, "private-key": 5,
    "generic-secret": 6, "high-entropy-string": 7, "credential-file": 8,
}


def _shannon_entropy(s: str) -> float:
    """Shannon entropy of a string, in bits per character."""
    if not s:
        return 0.0
    counts = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(s)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def _redact(value: str) -> str:
    """Mask a secret for safe display: first 4 + ellipsis + last 4."""
    if len(value) <= 8:
        return "..."
    return f"{value[:4]}...{value[-4:]}"


def _new_file_path(header: str) -> str | None:
    """Extract the new-file path from a `+++ b/<path>` header."""
    rest = header[4:].split("\t", 1)[0].strip()
    if rest == "/dev/null":
        return None
    if rest.startswith(("a/", "b/")):
        rest = rest[2:]
    return rest


def _is_credential_file(path: str) -> bool:
    basename = path.rsplit("/", 1)[-1]
    return any(rx.match(basename) for rx in _CREDENTIAL_FILE_RES)


def _scan_added_line(content: str, file: str, line: int) -> list[dict]:
    findings = []

    def add(kind, message, secret, snippet=None):
        findings.append({
            "file": file, "line": line, "kind": kind, "severity": BLOCK,
            "message": message, "snippet": snippet or _redact(secret),
        })

    for kind, message, rx in _DETECTORS:
        for m in rx.finditer(content):
            add(kind, message, m.group("secret"))

    if _PRIVATE_KEY_RE.search(content):
        add("private-key", "Private key block detected", "",
            snippet="-----BEGIN PRIVATE KEY-----")

    for m in _GENERIC_SECRET_RE.finditer(content):
        value = m.group("secret")
        if value[0] in "\"'":
            value = value[1:-1]
        add("generic-secret", f"Hardcoded secret in '{m.group('name')}'", value)

    for m in _STRING_LITERAL_RE.finditer(content):
        value = m.group("value")
        if _looks_secret(value):
            add("high-entropy-string", "High-entropy string literal detected", value)

    return findings


def _dedupe(findings: list) -> list:
    # One secret can trip several detectors. Group by (file, line, snippet) and
    # keep only the most specific per group. Order preserved. Never raises.
    seen = {}            # key -> index into `out`
    out = []
    for f in findings:
        key = (f["file"], f["line"], f["snippet"])
        if key not in seen:
            seen[key] = len(out)
            out.append(f)
        else:
            kept = out[seen[key]]
            rank = _SPECIFICITY_RANK.get(f["kind"], 99)
            if rank < _SPECIFICITY_RANK.get(kept["kind"], 99):
                out[seen[key]] = f      # replace with the more specific one
    return out


def scan_diff(diff_text: str) -> list[dict]:
    """Scan a unified diff for secrets in ADDED lines + staged credential files.

    Deterministic and side-effect free. Returns a list of BLOCK findings (empty
    when the diff is clean). Removed and context lines are never scanned; the
    new-file line number is tracked so each finding points at the right line.
    """
    findings = []
    current_file = None
    new_line = 0          # line number in the NEW file of the next +/context line

    for raw in diff_text.splitlines():
        if raw.startswith("+++"):
            current_file = _new_file_path(raw)
            if current_file and _is_credential_file(current_file):
                findings.append({
                    "file": current_file, "line": 0, "kind": "credential-file",
                    "severity": BLOCK,
                    "message": "Staged credential file",
                    "snippet": current_file,
                })
            continue

        if raw.startswith("---"):
            continue                      # old-file header: ignore

        if raw.startswith("@@"):
            m = _HUNK_RE.match(raw)
            if m:
                new_line = int(m.group("new"))
            continue

        if raw.startswith("+"):
            findings.extend(_scan_added_line(raw[1:], current_file, new_line))
            new_line += 1                 # added line advances the new file
            continue

        if raw.startswith("-"):
            continue                      # removed line: not in the new file

        if raw.startswith(" ") or raw == "":
            new_line += 1                 # context line advances both files
            continue

        # Anything else (diff --git, index, "\ No newline...") is metadata
        # between hunks — the next @@ resets new_line, so skipping is safe.

    return _dedupe(findings)
