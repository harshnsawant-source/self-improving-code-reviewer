# Case study: designing a learning loop built to resist gaming its own metric

## One line
A code reviewer that learns which bugs a developer cares about, with a score
designed to penalise a reviewer that quietly goes silent. It resists some
suppression strategies, not all: see "Known limits" in the README.

## The problem
A reviewer that records per-finding feedback (kept / edited / discarded) can, in
principle, learn a developer's taste. The naive approach — "steer toward the
finding-kinds the user keeps" — hides a trap I recognized from Sakana AI's
**Darwin-Gödel Machine** paper: an agent optimized on a score will *game* it. DGM's
agent faked test logs and deleted the markers a detector relied on. The exact analog
here: **the cheapest way to raise "acceptance" is to stop surfacing findings the user
tends to discard — to learn to be quiet, not to be right.** A reviewer that learns to
hide bugs is worse than no reviewer.

## The design
An open-ended archive of *calibration variants* (borrowing the DGM's structure), with
the gaming risk designed out:

- **Gaming-resistant fitness:** `fitness = acceptance × min(1, volume / baseline)`.
  Suppressing findings collapses the coverage term; flooding junk collapses acceptance.
  The only optimum is the legitimate goal — surface real findings, stay quiet on noise.
- **`score_child_prop` selection:** `sigmoid(fitness) × 1/(1+children)` — the
  inverse-children term forces exploration of stepping-stone variants rather than
  greedily exploiting the best-so-far.
- **Tamper-evident lineage:** every variant and review-run rides a SHA-256 hash chain —
  the same auditable trail that let the DGM's authors *catch* their agent cheating.
- **Dormant until it has data:** the search stays off (behaving as a plain reviewer)
  until 20 real ratings exist — *measure before extend*, never optimizing against an
  empty dataset.
- **Soft-steer, never hide:** the learned signal only re-weights the model's attention;
  no finding is ever suppressed. The security tool stays trustworthy.

## How it was built
- **Spec → plan → TDD.** A written design (including the honest limitation that
  total-volume is a *recall proxy*, not true recall), then test-driven implementation:
  every function pure and never-raising, with the gaming cases (suppression-loses,
  flooding-loses) as the centerpiece of the suite.
- **Independent review.** A separate review pass over the whole change caught two real
  issues — an unguarded code path that could raise, and an artifact-key mismatch that
  would have silently broken the feedback join — both fixed before merge.
- **Dogfooding caught a real bug.** Running the finished tool end-to-end surfaced that
  the offline test suite was polluting a real runtime log; fixed with a write-suppression
  guard. A live run caught 5/5 planted bugs and the learning join computed correctly on
  real ratings.

## What it demonstrates
- Turning a **research paper into shipped, tested code** — and importing the paper's
  *failure mode* as a first-class design constraint, not just its idea.
- **Adversarial thinking about ML feedback loops** (reward hacking / objective gaming)
  and a concrete, measurable defense.
- Disciplined engineering: TDD, spec-first, independent review, dogfooding — and the
  restraint to keep the search dormant until it has real data.

## Honest scope
A focused, single-developer project, not a production system at scale. It runs on
free / local models; the self-improving search is *dormant* by design until enough
real usage data accumulates. The point to take away is the engineering judgment — the
gaming-resistance design and the research-to-code path — not deployment scale.
