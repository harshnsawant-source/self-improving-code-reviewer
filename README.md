# Self-Improving Code Reviewer

A private, local-first code reviewer that **learns which bug-kinds a developer
actually cares about**, with a scoring rule designed to penalise a reviewer that
simply reports less.

The learning loop is inspired by Sakana AI's [Darwin-Gödel Machine](https://arxiv.org/abs/2505.22954)
(an open-ended archive of self-improving variants), with a fitness function built to
resist its central failure mode: an agent *gaming its own metric*.

> Extracted as a standalone, dependency-light project from a larger multi-agent
> system. Pure Python standard library; the only external dependency is a local
> [Ollama](https://ollama.com) for the LLM bug pass (and that pass degrades
> gracefully if it's absent).

---

## What it does

Run it over a git diff and it makes two passes:

1. **Pass 1 — secret scan** (`reviewer/secret_scan.py`): deterministic, stdlib-only.
   Finds AWS / Stripe / GitHub / Slack / Google keys, private-key blocks, generic
   credential assignments, high-entropy literals, and staged credential files.
   Secrets are **redacted** in output and **block** the commit (exit 1). No network,
   no LLM — the scan that guards your secrets must never leak them.

2. **Pass 2 — bug review** (`reviewer/review_agent.py`): an LLM reviews the *added*
   lines for logic errors, unhandled edge cases, swallowed exceptions, leaked
   resources. Advisory (WARN); never blocks. Local by default (`--cloud` opts into
   a larger model, with a gate that refuses to send a secret-bearing diff off-device).

## The interesting part: a learning loop built to resist gaming

You rate each finding (`kept` / `edited` / `discarded`). Those ratings feed back
into the reviewer so it steers toward the bug-kinds you value — **soft-steer only,
so it never hides a finding.**

The naive version of "optimize for acceptance" has a trap, made famous by the
Darwin-Gödel Machine: an agent rewarded on a score will *game* it. The cheapest way
to raise "acceptance" here is to **stop surfacing findings you tend to discard —
to go quiet, not to get better.** A reviewer that learns to hide bugs is worse than
useless.

So the loop is built around a **gaming-resistant fitness**:

```
fitness(variant) = acceptance × min(1, volume / baseline)
```

- **Suppress findings to lift acceptance** → the coverage term collapses → fitness drops.
- **Flood junk findings** → acceptance collapses → fitness drops.
- The intended way to win is the legitimate one: surface real findings, stay quiet on noise.

**Known limits.** The score resists some suppression strategies, not all. If every
finding is rated and a variant drops exactly the findings that would have been
rejected, accepted findings divided by the baseline is unchanged, so fitness stays
level instead of falling. Finding volume also says nothing about missed bugs: recall
is not measured. Automatic proposal of new variants is not wired up yet; selection
currently runs over the variants already in the archive.

The mechanics (`reviewer/review_variants.py`):

- An **archive of calibration variants** (the thresholds that decide which bug-kinds
  to steer), each a genome `{valued, noisy, min_n}`.
- **`score_child_prop` selection** (ported from the DGM): `sigmoid(fitness) × 1/(1+children)`
  — the inverse-children term forces exploration of stepping-stone variants instead of
  greedily exploiting the current best.
- A **tamper-evident hash chain** (`reviewer/provenance.py`) over every variant and
  review-run — the auditable lineage that, in the DGM, is what let researchers *catch*
  the agent cheating.
- **Dormant until it has data**: the search stays off (behaving as a plain reviewer)
  until 20 real ratings exist — *measure before extend*, so it never optimizes against
  an empty dataset.

## Quickstart

Requires **Python 3.10+**. For the bug pass, a local [Ollama](https://ollama.com)
with a code model (e.g. `ollama pull qwen3.5:4b`); Pass 1 needs nothing.

```sh
# run the offline test battery (no network, no LLM)
python run_tests.py

# review your staged changes
git add -p
python -m reviewer.cli                 # secrets block; local bug pass
python -m reviewer.cli --cloud         # stronger bug pass via the cloud model
python -m reviewer.cli --secrets-only  # fast: deterministic secret scan only
python -m reviewer.cli --cloud --rate  # rate each finding -> feeds the learning loop
```

### As a pre-commit hook

```sh
printf '#!/bin/sh\npython -m reviewer.cli --secrets-only\n' > .git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
```

Secrets now block every commit for free; swap in `--cloud` when you want the bug
review (and `--rate` afterward to bank ratings).

## Tests

Script-style suites, fully offline and deterministic:

- `tests/test_secret_scan.py` — Pass 1 detection, redaction, removed-line safety.
- `tests/test_review_prefs.py` — the v2 nudge: aggregation, privacy, cold-start.
- `tests/test_review_variants.py` — **the gaming-resistance centerpiece**: suppression
  loses, flooding loses, honest wins; selection math; the dormancy gate; never-raises.

## Design notes

- **Pure & resilient**: every read-path function is deterministic and never raises
  (best-effort → neutral result); writers are best-effort and never block a review.
- **Privacy**: the only thing that reaches the model is the diff under review plus a
  preference nudge containing *finding-kind names only* — never paths, messages, or
  code — so the learned signal is safe even under `--cloud`.
- **Honest limitation**: with no ground-truth "was this a real bug" label, the coverage
  guard uses total-volume-vs-baseline as a *recall proxy*, not true recall. Mitigated by
  the soft-steer never-hide property, dormancy, and the auditable lineage.
- Built spec-first with test-driven development and an independent review pass.

## License

MIT — see [LICENSE](LICENSE).
