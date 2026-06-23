"""Pass 2 of the code reviewer: LLM bug/correctness review of a unified diff's
ADDED lines — logic errors, unhandled edge cases (None/empty/zero/overflow),
swallowed or mis-raised exceptions, leaked resources, footguns. NOT style.
Findings are WARN severity (advisory; they never block, unlike Pass 1's secrets).

Privacy:
  - Default review is LOCAL (`sensitive=True` pins the local model — the diff
    never leaves the device).
  - allow_cloud=True is an explicit opt-in that routes to the larger free cloud
    model.

The bug pass is driven by the active calibration VARIANT (reviewer-v3): the
learned, gaming-resistant preferences soft-steer the prompt. Under the genesis
variant the prompt is byte-identical to a plain reviewer.
"""

import json
import re

from reviewer.llm import query_llm
from reviewer.review_prefs import finding_prefs, prompt_nudge
from reviewer.review_variants import select_variant, record_run, genome_id


class ReviewAgent:

    def review(self, diff_text: str, allow_cloud: bool = False) -> list[dict]:

        findings = []

        # Reviewer-v3: the active calibration variant (= genesis while dormant)
        # drives the v2 soft-steer nudge. Byte-identical to v2 under genesis.
        active = select_variant()
        nudge = prompt_nudge(finding_prefs(), min_n=active["min_n"],
                             valued=active["valued"], noisy=active["noisy"])
        pref_line = (
            f"Reviewer preferences from past feedback: {nudge}. "
            "Only surface findings you are confident are real.\n"
            if nudge else ""
        )

        # Per-file sections so a large diff never overflows the model context.
        sections = re.split(r'(?=^diff --git)', diff_text or "", flags=re.MULTILINE)

        for section in sections:
            if not section.strip():
                continue

            file_match = re.search(r'^diff --git a/.* b/(.+)', section, flags=re.MULTILINE)
            file_path = file_match.group(1).strip() if file_match else "unknown"

            # Collect ADDED lines with best-effort new-file line numbers.
            added_lines = []
            line_number = 0
            for line in section.splitlines():
                if line.startswith('@@'):
                    hunk = re.search(r'\+(\d+)', line)
                    if hunk:
                        line_number = int(hunk.group(1)) - 1
                elif line.startswith('+') and not line.startswith('+++'):
                    line_number += 1
                    added_lines.append((line_number, line[1:]))
                elif not line.startswith('-'):
                    line_number += 1

            if not added_lines:
                continue

            code = "\n".join(f"{num:>4}: {content}" for num, content in added_lines)
            prompt = (
                "You are reviewing a code diff for correctness and bugs.\n"
                "Analyze ONLY the added lines below. Look for: logic errors; "
                "unhandled edge cases (None, empty, zero, overflow); swallowed or "
                "mis-raised exceptions; leaked/unclosed resources; obvious "
                "footguns. DO NOT comment on style or formatting.\n"
                f"{pref_line}"
                "\n"
                "Respond ONLY with a JSON object of the form:\n"
                '{"findings": [{"line": <int>, "kind": "<bug|edge-case|'
                'error-handling|resource-leak>", "severity": "WARN", '
                '"message": "<what is wrong>", "snippet": "<the offending line>"}]}\n'
                'If there are no issues, return {"findings": []}.\n\n'
                f"File: {file_path}\n"
                f"Added lines (prefixed with their line number):\n{code}\n"
            )

            response = query_llm(
                prompt,
                fmt="json",
                max_tokens=2000,
                sensitive=not allow_cloud,
                prefer_cloud=allow_cloud,
            )

            for finding in self._parse(response):
                if not isinstance(finding, dict):
                    continue                      # model returned junk for an item
                finding["severity"] = "WARN"      # advisory regardless of model
                finding.setdefault("file", file_path)
                findings.append(finding)

        # Reviewer-v3: best-effort run receipt — the join key between these
        # findings and the variant that produced them. The artifact format MUST
        # match the CLI's rating key exactly ('?'/'issue' defaults) or the
        # fitness join silently breaks. Never blocks the review.
        record_run(genome_id(active),
                   [f"{f.get('file', '?')}:{f.get('line', '?')}:{f.get('kind', 'issue')}"
                    for f in findings])

        return findings

    @staticmethod
    def _parse(response) -> list:
        # Defensive: the model may fence JSON, add prose, or emit junk. Try a
        # direct parse, then the first {...} block; never raise.
        text = str(response or "").strip()
        for candidate in (text, _first_brace_block(text)):
            if not candidate:
                continue
            try:
                data = json.loads(candidate)
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(data, dict) and isinstance(data.get("findings"), list):
                return data["findings"]
            if isinstance(data, list):
                return data
        return []


def _first_brace_block(text: str):
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return text[start:end + 1]
    return ""
