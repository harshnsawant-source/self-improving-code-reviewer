import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reviewer.review_variants import GENESIS, STEP, genome_id, mutate

PASS, FAIL = [], []


def check(name, cond):
    (PASS if cond else FAIL).append(name)
    print(("PASS" if cond else "FAIL"), "-", name)


# --- genome_id: stable + order-independent + equal genomes share an id ---
a = {"valued": 0.6, "noisy": 0.34, "min_n": 3}
b = {"min_n": 3, "noisy": 0.34, "valued": 0.6}          # different key order
check("genome_id: stable", genome_id(a) == genome_id(a))
check("genome_id: order-independent", genome_id(a) == genome_id(b))
check("genome_id: 12 hex chars", len(genome_id(a)) == 12)
check("genome_id: distinct genomes differ",
      genome_id(a) != genome_id({"valued": 0.65, "noisy": 0.34, "min_n": 3}))
check("genome_id: bad input -> ''", genome_id(None) == "")

# --- mutate: deterministic for a fixed salt ---
m1 = mutate(GENESIS, "seed-1")
m2 = mutate(GENESIS, "seed-1")
check("mutate: deterministic", genome_id(m1) == genome_id(m2))

# --- mutate: always a different genome than the parent ---
check("mutate: differs from parent", genome_id(m1) != genome_id(GENESIS))
diffs = {genome_id(mutate(GENESIS, f"s{i}")) for i in range(8)}
check("mutate: none collapse onto parent", genome_id(GENESIS) not in diffs)

# --- mutate: invariants hold (0 <= noisy < valued <= 1, min_n >= 1) ---
def ok(g):
    return 0.0 <= g["noisy"] < g["valued"] <= 1.0 and g["min_n"] >= 1

check("mutate: invariants hold across salts",
      all(ok(mutate(GENESIS, f"x{i}")) for i in range(20)))
# from an edge genome (valued at the ceiling) mutate must still move + stay valid
edge = {"valued": 1.0, "noisy": 0.95, "min_n": 1}
me = mutate(edge, "edge")
check("mutate: edge genome stays valid + moves",
      ok(me) and genome_id(me) != genome_id(edge))

# --- archive I/O: records ride the provenance chain, readers split by kind ---
import tempfile
from pathlib import Path

from reviewer.provenance import verify_chain
from reviewer.review_variants import (record_variant, record_run,
                                      load_variants, load_receipts)


def new_arc():
    return Path(tempfile.mkdtemp(prefix="rev_variants_")) / "variants.jsonl"


arc = new_arc()
check("record_variant: ok", record_variant(GENESIS, None, path=arc) is True)
child = mutate(GENESIS, "s1")
check("record_variant: child ok",
      record_variant(child, genome_id(GENESIS), path=arc) is True)
check("record_run: ok",
      record_run(genome_id(GENESIS), ["x.py:1:bug", "x.py:2:edge-case"], path=arc) is True)

variants = load_variants(path=arc)
receipts = load_receipts(path=arc)
check("load_variants: two variant records", len(variants) == 2)
check("load_variants: genome + id present",
      variants[0]["id"] == genome_id(GENESIS) and variants[0]["genome"] == GENESIS)
check("load_variants: child carries parent_id",
      variants[1]["parent_id"] == genome_id(GENESIS))
check("load_receipts: one receipt, artifacts intact",
      len(receipts) == 1 and receipts[0]["artifacts"] == ["x.py:1:bug", "x.py:2:edge-case"])
check("load_receipts: excludes variant records",
      all(r.get("kind") == "review-run" for r in receipts))
check("archive: chain verifies", verify_chain(arc)[0] is True)

# resilience: missing path -> empty lists, no raise
check("load_variants: missing path -> []", load_variants(path=new_arc()) == [])
check("load_receipts: missing path -> []", load_receipts(path=new_arc()) == [])

# REVIEWER_TESTING write-suppression: the battery exercises review() -> record_run,
# so default-path writes must be suppressed (no real-log pollution); explicit temp
# paths must still write.
import os as _os
from reviewer.paths import VARIANT_ARCHIVE_LOG as _VAL

_prev = _os.environ.get("REVIEWER_TESTING")
_os.environ["REVIEWER_TESTING"] = "1"
check("record_run: default real path suppressed under REVIEWER_TESTING",
      record_run("zzz", ["a:1:bug"], path=_VAL) is False)
_tmp = new_arc()
check("record_run: explicit temp path writes even under REVIEWER_TESTING",
      record_run("zzz", ["a:1:bug"], path=_tmp) is True and len(load_receipts(path=_tmp)) == 1)
if _prev is None:
    _os.environ.pop("REVIEWER_TESTING", None)
else:
    _os.environ["REVIEWER_TESTING"] = _prev

# --- fitness: suppression and flooding both LOSE to honest coverage ---
from reviewer.disposition import record as drecord, KEPT, DISCARDED
from reviewer.provenance import read_chain
from reviewer.review_variants import (baseline_volume, acceptance, coverage,
                                      fitness, REVIEW_FINDING, MIN_RATINGS)


def seed():
    # Fresh paired logs: a variant archive (receipts) + a dispositions chain.
    base = Path(tempfile.mkdtemp(prefix="rev_fit_"))
    return base / "variants.jsonl", base / "dispositions.jsonl"


def run_with_ratings(arc, disp, vid, n_runs, per_run, disposition):
    # Emit n_runs receipts of `per_run` findings each for variant `vid`, and rate
    # every one of those findings on the dispositions chain.
    for run in range(n_runs):
        arts = [f"{vid}-r{run}-f{i}:0:bug" for i in range(per_run)]
        record_run(vid, arts, path=arc)
        for a in arts:
            drecord(a, REVIEW_FINDING, disposition, path=disp)


GID = genome_id(GENESIS)
arc, disp = seed()
# genesis baseline: 4 runs x 5 findings/run  => baseline volume 5.0.
run_with_ratings(arc, disp, GID, 4, 5, KEPT)
receipts = load_receipts(path=arc)
check("baseline_volume: genesis mean findings/run",
      abs(baseline_volume(receipts) - 5.0) < 1e-9)

# honest variant H: volume == baseline, mostly kept.
HID = "honest000000"
run_with_ratings(arc, disp, HID, 3, 5, KEPT)
# suppressor S: 1 finding/run (volume 1 vs baseline 5), all kept => acc 1.0.
SID = "suppress0000"
run_with_ratings(arc, disp, SID, 3, 1, KEPT)
# flooder F: 10 findings/run, all discarded => acc 0.0.
FID = "flood0000000"
run_with_ratings(arc, disp, FID, 3, 10, DISCARDED)

receipts = load_receipts(path=arc)
dispositions = read_chain(disp)
bvol = baseline_volume(receipts)
fh = fitness(HID, receipts, dispositions, bvol)
fs = fitness(SID, receipts, dispositions, bvol)
ff = fitness(FID, receipts, dispositions, bvol)

check("fitness: honest scores high", fh is not None and fh > 0.6)
check("fitness: SUPPRESSION loses (coverage term)", fs is not None and fs < 0.3 and fs < fh)
check("fitness: FLOODING loses (acceptance term)", ff is not None and ff < 0.3 and ff < fh)
check("coverage: suppressor capped low",
      abs(coverage(SID, receipts, bvol) - 0.2) < 1e-9)
check("coverage: flooder capped at 1.0", coverage(FID, receipts, bvol) == 1.0)

# acceptance reports (mean, n); below MIN_RATINGS -> fitness None.
acc, n = acceptance(HID, receipts, dispositions)
check("acceptance: honest mean ~1.0, n=15", abs(acc - 1.0) < 1e-9 and n == 15)
arc2, disp2 = seed()
run_with_ratings(arc2, disp2, "thin00000000", 2, 1, KEPT)   # only 2 ratings
r2 = load_receipts(path=arc2)
check("fitness: under MIN_RATINGS -> None",
      fitness("thin00000000", r2, read_chain(disp2), 5.0) is None)

# --- selection: DGM score_child_prop (sigmoid x inverse-children) ---
from reviewer.review_variants import child_counts, selection_weights

vs = [
    {"id": "P", "genome": GENESIS, "parent_id": None},
    {"id": "A", "genome": GENESIS, "parent_id": "P"},     # child of P
    {"id": "B", "genome": GENESIS, "parent_id": "P"},     # child of P
]
cc = child_counts(vs)
check("child_counts: P has two children", cc.get("P") == 2 and cc.get("A", 0) == 0)

# Equal fitness, but P is over-exploited (2 children) vs fresh A (0 children).
fits = {"P": 0.8, "A": 0.8, "B": None}                    # B not yet judged
w = selection_weights(vs, fits, cc)
check("selection: None-fitness excluded", "B" not in w)
check("selection: normalized to 1.0", abs(sum(w.values()) - 1.0) < 1e-9)
check("selection: over-exploited parent down-weighted", w["A"] > w["P"])
check("selection: all-None -> empty",
      selection_weights(vs, {"P": None, "A": None, "B": None}, cc) == {})

# --- select_variant: dormant until ACTIVATION_N ratings, then picks the best ---
from reviewer.review_variants import select_variant, ACTIVATION_N

arc3, disp3 = seed()
# Archive has a clearly-superior variant, but ratings are below the gate.
record_variant(GENESIS, None, path=arc3)
WIN = {"valued": 0.7, "noisy": 0.3, "min_n": 4}
record_variant(WIN, genome_id(GENESIS), path=arc3)
run_with_ratings(arc3, disp3, genome_id(WIN), 3, 5, KEPT)   # 15 ratings (< 20)

check("select_variant: dormant returns GENESIS",
      select_variant(path=arc3, dispositions_path=disp3) == GENESIS)

# Cross the gate: add genesis ratings so total >= ACTIVATION_N. Genesis volume
# matches WIN's, so WIN is the only *judged* non-genesis variant and wins.
run_with_ratings(arc3, disp3, genome_id(GENESIS), 1, 5, KEPT)   # +5 => 20 total
chosen = select_variant(path=arc3, dispositions_path=disp3)
check("select_variant: live picks the best judged variant", chosen == WIN)

# Empty archive but enough ratings -> still GENESIS (nothing to select).
arc4, disp4 = seed()
run_with_ratings(arc4, disp4, genome_id(GENESIS), 4, 5, KEPT)   # 20 genesis ratings
check("select_variant: live with no non-genesis variants -> GENESIS",
      select_variant(path=arc4, dispositions_path=disp4) == GENESIS)

# resilience: a corrupt judged variant past the gate must NOT raise (never-raises
# contract) — bad genome triggers the live-branch fallback to genesis.
from reviewer.provenance import chain_append as _cappend
arc5, disp5 = seed()
run_with_ratings(arc5, disp5, genome_id(GENESIS), 1, 5, KEPT)    # baseline + 5 ratings
_cappend(Path(arc5), {"kind": "variant", "id": "badv",
                      "genome": "not-a-dict", "parent_id": genome_id(GENESIS)})
run_with_ratings(arc5, disp5, "badv", 3, 5, KEPT)               # +15 => 20, badv judged
try:
    _res = select_variant(path=arc5, dispositions_path=disp5)
    _raised = False
except Exception:
    _raised = True
check("select_variant: corrupt variant never raises -> GENESIS",
      not _raised and _res == GENESIS)

# --- integration: review() is driven by select_variant + writes a receipt ---
import reviewer.review_agent as ra

_captured = {}


def _fake_query_llm(prompt, *a, **k):
    _captured["prompt"] = prompt
    return '{"findings": [{"line": 1, "kind": "bug", "message": "x", "snippet": "y"}]}'


def _fake_record_run(variant_id, artifacts, *a, **k):
    _captured["variant_id"] = variant_id
    _captured["artifacts"] = list(artifacts)
    return True


ra.query_llm = _fake_query_llm
ra.record_run = _fake_record_run
ra.finding_prefs = lambda *a, **k: {}                 # cold -> empty nudge
ra.select_variant = lambda *a, **k: dict(GENESIS)     # dormant -> genesis

_diff = (
    "diff --git a/x.py b/x.py\n"
    "--- a/x.py\n"
    "+++ b/x.py\n"
    "@@ -0,0 +1,1 @@\n"
    "+x = 1 / 0\n"
)
out = ra.ReviewAgent().review(_diff)

check("integration: genesis prompt has no preference line",
      "Reviewer preferences" not in _captured["prompt"])
check("integration: receipt tagged with genesis variant id",
      _captured["variant_id"] == genome_id(GENESIS))
check("integration: receipt artifacts are file:line:kind",
      _captured["artifacts"] == ["x.py:1:bug"])

# a non-genesis variant with custom thresholds drives the nudge
ra.finding_prefs = lambda *a, **k: {"edge-case": {"acceptance": 1.0, "n": 5}}
ra.select_variant = lambda *a, **k: {"valued": 0.7, "noisy": 0.3, "min_n": 4}
ra.ReviewAgent().review(_diff)
check("integration: warm prompt carries the nudge",
      "Reviewer preferences" in _captured["prompt"] and "edge-case" in _captured["prompt"])

# prompt_nudge threshold override is honored (kind judged only past `valued`)
from reviewer.review_prefs import prompt_nudge as pn
check("prompt_nudge: valued override gates the kind",
      pn({"bug": {"acceptance": 0.65, "n": 5}}, valued=0.7) == ""
      and "you value bug" in pn({"bug": {"acceptance": 0.65, "n": 5}}, valued=0.6))

# privacy: under a NON-genesis variant the nudge still names only finding-kinds
# + fixed framing — no digits / line-numbers / path substrings.
_nud = pn({"edge-case": {"acceptance": 1.0, "n": 5},
           "resource-leak": {"acceptance": 0.0, "n": 5}},
          min_n=4, valued=0.7, noisy=0.3)
check("privacy: non-genesis nudge leaks only kind names",
      "edge-case" in _nud and "resource-leak" in _nud
      and ".py" not in _nud and not any(c.isdigit() for c in _nud))

print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)
