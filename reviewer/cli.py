"""`reviewer` CLI — the code reviewer entry point.

Runs Pass 1 (deterministic secrets/privacy scan, BLOCK) and Pass 2 (LLM
bug/correctness review, WARN) over the repo's STAGED diff, prints a grouped
report, and exits non-zero when secrets are present (so it can gate a commit).
Local-first by default; `--cloud` opts the bug pass into the larger free cloud
model.

Cloud-secret safety gate: if --cloud is requested but Pass 1 finds secrets, the
diff is NOT sent to the cloud (that would exfiltrate the secret you just caught)
— the bug pass falls back to LOCAL and a warning is printed. --force-cloud
overrides this for the rare deliberate case.

Run from inside the repo you want reviewed:
    python -m reviewer.cli                 # review staged diff, local
    python -m reviewer.cli --cloud         # bug pass may use the cloud model
    python -m reviewer.cli --secrets-only  # fast: deterministic secret scan only
    python -m reviewer.cli --cloud --rate  # rate each finding (feeds the loop)
"""

import subprocess
import sys
from argparse import ArgumentParser

from reviewer.secret_scan import scan_diff
from reviewer.review_agent import ReviewAgent
from reviewer.disposition import record, KEPT, EDITED, DISCARDED


class NotAGitRepo(Exception):
    """Raised when the current directory is not a usable git repository."""


def get_staged_diff() -> str:
    # `git diff --cached` over the CURRENT working directory (the repo under
    # review). Raises NotAGitRepo on a missing git or a non-repo.
    try:
        result = subprocess.run(
            ["git", "diff", "--cached", "--unified=3"],
            capture_output=True, text=True, check=True,
        )
        return result.stdout
    except FileNotFoundError:
        raise NotAGitRepo("git is not installed or not on PATH.")
    except subprocess.CalledProcessError:
        raise NotAGitRepo("not a git repository (or git failed).")


def cloud_decision(block_findings: list, allow_cloud: bool, force_cloud: bool) -> tuple[bool, str]:
    # Returns (use_cloud, notice). Secure by default: never send a diff that
    # contains a freshly-detected secret to the cloud unless explicitly forced.
    if not allow_cloud:
        return False, ""
    if not block_findings:
        return True, ""
    if not force_cloud:
        return False, (
            "WARNING: Secrets found; diff NOT sent to the cloud. "
            "Bug pass running locally. Use --force-cloud to override."
        )
    return True, "NOTICE: --force-cloud used; secret-bearing diff sent to the cloud."


def review_diff(diff_text: str, allow_cloud: bool = False, force_cloud: bool = False,
                secrets_only: bool = False):
    block = scan_diff(diff_text)
    if secrets_only:
        # Fast path: deterministic secret scan only — no LLM/cloud call, no bug
        # pass. Used by the pre-commit hook's secrets-only mode.
        return block, [], ""
    use_cloud, notice = cloud_decision(block, allow_cloud, force_cloud)
    warn = ReviewAgent().review(diff_text, allow_cloud=use_cloud)
    return block, warn, notice


def _format(f: dict) -> str:
    head = (f"[{f.get('severity', '?')}] {f.get('file', '?')}:"
            f"{f.get('line', '?')} {f.get('kind', 'issue')}: "
            f"{f.get('message', '')}")
    snippet = f.get("snippet")
    return f"{head} | {snippet}" if snippet else head


def _by_location(f: dict):
    return (str(f.get("file", "")), f.get("line") or 0)


def render(block: list, warn: list) -> str:
    if not block and not warn:
        return "No issues found. Nothing leaves the box."

    out = []
    if block:
        out.append("BLOCKING (secrets / credentials)")
        out.append("-" * 32)
        out += [_format(f) for f in sorted(block, key=_by_location)]
    if warn:
        if block:
            out.append("")
        out.append("WARNINGS (bugs / correctness)")
        out.append("-" * 29)
        out += [_format(f) for f in sorted(warn, key=_by_location)]

    out.append("")
    out.append(f"{len(block)} blocking, {len(warn)} warnings")
    return "\n".join(out)


def exit_code(block: list, warn: list) -> int:
    # Secrets gate the command; warnings never do.
    return 1 if block else 0


_RATING = {"k": KEPT, "e": EDITED, "d": DISCARDED}


def rate_findings(findings: list) -> None:
    # Prompt a verdict per finding and feed it to the learning loop. Best-effort.
    for f in findings:
        artifact = f"{f.get('file', '?')}:{f.get('line', '?')}:{f.get('kind', 'issue')}"
        while True:
            try:
                choice = input(
                    f"[k]ept / [e]dited / [d]iscarded / [s]kip ({artifact}): "
                ).strip().lower()
            except (EOFError, KeyboardInterrupt):
                print("\nStopping ratings.")
                return
            if choice == "s":
                break
            if choice in _RATING:
                record(artifact, "review-finding", _RATING[choice])
                break
            print("  enter k, e, d, or s")


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = ArgumentParser(prog="reviewer",
                            description="Self-improving code reviewer over the staged diff.")
    parser.add_argument("path", nargs="?", default=".",
                        help="repo path (informational; the staged diff is read from cwd)")
    parser.add_argument("--cloud", action="store_true",
                        help="allow the bug pass to use the cloud model")
    parser.add_argument("--force-cloud", action="store_true",
                        help="override the secret gate and send to the cloud anyway")
    parser.add_argument("--rate", action="store_true",
                        help="rate each finding to feed the learning loop")
    parser.add_argument("--secrets-only", action="store_true",
                        help="run only the deterministic secret scan (fast, no LLM/cloud)")
    args = parser.parse_args(argv)

    try:
        diff_text = get_staged_diff()
    except NotAGitRepo as err:
        print(str(err))
        return 2

    if not diff_text.strip():
        print("Nothing staged to review.")
        return 0

    # --force-cloud implies opting into the cloud in the first place.
    allow_cloud = args.cloud or args.force_cloud
    block, warn, notice = review_diff(diff_text, allow_cloud=allow_cloud,
                                      force_cloud=args.force_cloud,
                                      secrets_only=args.secrets_only)
    if notice:
        print(notice)
    print(render(block, warn))

    if args.rate:
        rate_findings(block + warn)

    return exit_code(block, warn)


if __name__ == "__main__":
    sys.exit(main())
