import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reviewer.disposition import record, KEPT, EDITED, DISCARDED
from reviewer.review_prefs import finding_prefs, prompt_nudge, REVIEW_FINDING, MIN_N

PASS, FAIL = [], []


def check(name, cond):
    (PASS if cond else FAIL).append(name)
    print(("PASS" if cond else "FAIL"), "-", name)


def new_log():
    return Path(tempfile.mkdtemp(prefix="rev_prefs_")) / "dispositions.jsonl"


# --- finding_prefs: aggregate acceptance + n per finding-kind ---
log = new_log()
for i in range(3):                                    # edge-case: 1.0, n=3
    record(f"core/a.py:{i}:edge-case", REVIEW_FINDING, KEPT, path=log)
for i in range(4):                                    # resource-leak: 0.0, n=4
    record(f"core/b.py:{i}:resource-leak", REVIEW_FINDING, DISCARDED, path=log)
record("core/c.py:1:bug", REVIEW_FINDING, KEPT, path=log)
record("core/c.py:2:bug", REVIEW_FINDING, KEPT, path=log)
record("core/c.py:3:bug", REVIEW_FINDING, EDITED, path=log)   # bug: (1+1+0.5)/3
record("draft1.md", "code-draft", KEPT, path=log)             # other kind: ignored

prefs = finding_prefs(path=log)
check("finding_prefs: edge-case 1.0 n=3",
      abs(prefs["edge-case"]["acceptance"] - 1.0) < 1e-9 and prefs["edge-case"]["n"] == 3)
check("finding_prefs: resource-leak 0.0 n=4",
      prefs["resource-leak"]["acceptance"] == 0.0 and prefs["resource-leak"]["n"] == 4)
check("finding_prefs: bug ~0.833 n=3",
      abs(prefs["bug"]["acceptance"] - (1 + 1 + 0.5) / 3) < 1e-9 and prefs["bug"]["n"] == 3)
check("finding_prefs: ignores non-review-finding kinds",
      "code-draft" not in prefs and len(prefs) == 3)

# --- artifact parsing: kind after LAST colon; colon-bearing path safe; malformed skipped ---
log2 = new_log()
record("C:/win/path/file.py:42:edge-case", REVIEW_FINDING, KEPT, path=log2)
record("nocolons", REVIEW_FINDING, KEPT, path=log2)
p2 = finding_prefs(path=log2)
check("parse: kind from last colon despite path colons",
      "edge-case" in p2 and p2["edge-case"]["n"] == 1)
check("parse: malformed artifact skipped", len(p2) == 1)

# --- prompt_nudge: cold-start / below MIN_N -> '' ---
check("nudge: empty prefs -> ''", prompt_nudge({}) == "")
check("nudge: below MIN_N -> ''",
      prompt_nudge({"bug": {"acceptance": 1.0, "n": MIN_N - 1}}) == "")

# --- prompt_nudge: valued + noisy phrasing; mid-range omitted ---
n = prompt_nudge(prefs)
check("nudge: names valued kinds",
      "you value" in n and "edge-case" in n and "bug" in n)
check("nudge: names noisy kinds",
      "you often discard" in n and "resource-leak" in n and "noise" in n)
check("nudge: mid-range kind omitted",
      prompt_nudge({"error-handling": {"acceptance": 0.5, "n": 5}}) == "")

# --- privacy: no path/line from source artifacts leaks into the nudge ---
check("privacy: no file path in nudge",
      "core/a.py" not in n and "core/b.py" not in n and ".py" not in n)
check("privacy: no line numbers in nudge", "42" not in n and ":1:" not in n)

# --- resilience: bad path -> {} ; junk -> '' ; never raises ---
check("resilience: unreadable path -> {}",
      finding_prefs(path=Path(tempfile.mkdtemp())) == {})
check("resilience: prompt_nudge(None) -> ''", prompt_nudge(None) == "")

# --- integration: the nudge rides into the bug-pass prompt ---
import reviewer.review_agent as ra

_captured = {}


def _fake_query_llm(prompt, *a, **k):
    _captured["prompt"] = prompt
    return '{"findings": []}'


ra.query_llm = _fake_query_llm
ra.record_run = lambda *a, **k: True                       # don't touch real logs
ra.select_variant = lambda *a, **k: {"valued": 0.6, "noisy": 0.34, "min_n": 3}

_diff = (
    "diff --git a/x.py b/x.py\n"
    "--- a/x.py\n"
    "+++ b/x.py\n"
    "@@ -0,0 +1,1 @@\n"
    "+x = 1 / 0\n"
)

ra.finding_prefs = lambda *a, **k: {}                       # cold
ra.ReviewAgent().review(_diff)
check("integration: cold prompt has no preference line",
      "Reviewer preferences" not in _captured["prompt"])

ra.finding_prefs = lambda *a, **k: {"edge-case": {"acceptance": 1.0, "n": 5}}
ra.ReviewAgent().review(_diff)
check("integration: warm prompt carries the nudge",
      "Reviewer preferences" in _captured["prompt"]
      and "edge-case" in _captured["prompt"])

print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)
