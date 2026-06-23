import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reviewer.secret_scan import scan_diff

PASS, FAIL = [], []


def check(name, cond):
    (PASS if cond else FAIL).append(name)
    print(("PASS" if cond else "FAIL"), "-", name)


def diff(body, path="a.py"):
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -0,0 +1,1 @@\n{body}\n")


# AWS access key in an added line -> BLOCK, redacted (full value never present).
res = scan_diff(diff('+TOKEN = "AKIAIOSFODNN7EXAMPLE"'))
check("aws key: detected as BLOCK", len(res) == 1 and res[0]["severity"] == "BLOCK")
check("aws key: kind is aws-access-key", res[0]["kind"] == "aws-access-key")
check("aws key: line number is 1", res[0]["line"] == 1)
check("aws key: redacted (full value absent)",
      "AKIAIOSFODNN7EXAMPLE" not in res[0]["snippet"] and "..." in res[0]["snippet"])

# Generic credential assignment.
res = scan_diff(diff('+password = "hunter2hunter2"'))
check("generic secret: detected", len(res) == 1 and res[0]["kind"] == "generic-secret")

# Clean code -> no findings.
check("clean diff: no findings", scan_diff(diff("+total = a + b")) == [])

# Staged credential file flagged on its path.
res = scan_diff("diff --git a/.env b/.env\n--- /dev/null\n+++ b/.env\n@@ -0,0 +1 @@\n+X=1\n")
check("credential file: .env flagged",
      any(f["kind"] == "credential-file" for f in res))

# Removed lines are NOT scanned (the secret is leaving, not entering).
removed = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n"
           "@@ -1 +0,0 @@\n-TOKEN = \"AKIAIOSFODNN7EXAMPLE\"\n")
check("removed line: not scanned", scan_diff(removed) == [])

# Deterministic: same input, same output.
d = diff('+key = "AKIAIOSFODNN7EXAMPLE"')
check("deterministic", scan_diff(d) == scan_diff(d))

print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)
