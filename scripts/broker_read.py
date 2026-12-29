#!/usr/bin/env python3
"""Read-only Robinhood access for every caller that must never trade.

One place for the broker deny-list. Callers: Beta's position pull, Charlie's
quotes/chains, the Daily Judge Audit, the Judge (judge_vote.py), Rocky
(rocky_consult.py) and the pre-market health probe. Only Beta's ORDER step
(after a Judge APPROVED verdict) runs Claude with the write tools available.

The deny-list removes every tool that can change the account under BOTH
Robinhood MCP registrations (claude.ai connector + local "robinhood-trading"
server scoped to ~), plus Claude Code's own file-writing tools
(Write/Edit/MultiEdit/NotebookEdit) so read-only callers cannot rewrite
state files (e.g. thesis_queue.md). Verified Oct 24 2026 that
--disallowedTools holds even with --dangerously-skip-permissions (the tool
disappears from the session). RESIDUAL GAP, accepted: Bash stays enabled for
callers that shell out to scripts/options_guard.py month; the callers that read
an agent-written file — the Judge (thesis_queue.md) and Rocky (Charlie's
proposal) — pass extra_disallowed=("Bash",) instead, and judge_vote.py injects
the monthly premium figure into the Judge's prompt. Still a strong guardrail,
not an OS-level sandbox.

CLI:
  broker_read.py [--max-turns 14] [--timeout 280] "<request>"
    → prints Claude's answer; exit code = Claude's exit code (124 on timeout).
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

CLAUDE = "/Users/johntytko/.local/bin/claude"
OPUS = "claude-opus-5-5"  # model policy (John, Oct 19/24 2026): arena runs Opus 5.5 high
WRITE_TOOL_NAMES = (
    "place_equity_order", "place_option_order", "place_crypto_order",
    "place_advanced_order", "cancel_advanced_order",  # stop/stop-limit/trailing/OCO (claude.ai connector)
    "cancel_equity_order", "cancel_option_order", "cancel_crypto_order",
    "exercise_option", "cancel_option_exercise",
    "decline_trade_approval",  # mutates pending approvals — not read-only
)
SERVER_PREFIXES = ("mcp__claude_ai_Robinhood_trading__", "mcp__robinhood-trading__")
BROKER_WRITE_TOOLS = ",".join(f"{srv}{t}" for srv in SERVER_PREFIXES for t in WRITE_TOOL_NAMES)
# Claude Code's own file-writing tools — "read-only" callers must never rewrite
# state files. Bash stays enabled in the shared list (some callers shell out to
# options_guard.py month); the Judge and Rocky deny it per-call via extra_disallowed.
LOCAL_WRITE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
DISALLOWED_TOOLS = BROKER_WRITE_TOOLS + "," + ",".join(LOCAL_WRITE_TOOLS)
PREFIX = ("READ-ONLY broker request: never place, cancel, modify or exercise any order "
          "(those tools are disabled in this session). ")


def checked_path(p):
    """Canonicalize a CLI-supplied path before it reaches open()/write (shared guard:
    judge_vote, polymarket_odds, option_payoff, rocky_consult). These CLIs are run
    only by our own agents on this machine, but a malformed path argument must never
    write outside its intended directory: any '..' segment is rejected outright and
    the result is fully resolved (absolute, symlinks expanded)."""
    q = Path(p).expanduser()
    if not q.is_absolute():
        q = Path.cwd() / q
    if ".." in q.parts:
        raise SystemExit(f"REJECTED path argument containing '..': {p}")
    return Path(os.path.realpath(q))


def read_only_cmd(prompt, max_turns=14, model=None, effort=None, extra_disallowed=()):
    """argv for a claude -p call with every broker write tool removed.
    extra_disallowed: per-caller tool names to deny on top of the shared list
    (judge_vote.py passes ("Bash",) — the Judge reads an agent-written queue)."""
    cmd = [CLAUDE, "-p", prompt]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    disallowed = DISALLOWED_TOOLS
    if extra_disallowed:
        disallowed = disallowed + "," + ",".join(extra_disallowed)
    return cmd + ["--max-turns", str(max_turns), "--dangerously-skip-permissions",
                  "--disallowedTools", disallowed]


def main():
    ap = argparse.ArgumentParser(description="Read-only Robinhood request via Claude")
    ap.add_argument("request")
    ap.add_argument("--max-turns", type=int, default=14)
    ap.add_argument("--timeout", type=int, default=280)
    ap.add_argument("--cwd", default="/Users/johntytko/trading-arena")
    a = ap.parse_args()
    request = a.request.strip()
    if not request or request.startswith("-"):
        # option-injection guard: the request is consumed as the VALUE of `-p`;
        # a leading '-' could smuggle a claude CLI flag past the deny-list.
        print("request must be non-empty and must not start with '-'")
        return 64
    try:
        # NOSONAR pythonsecurity:S8705 — request is bound as the VALUE of `-p` (read_only_cmd),
        # never as a flag: argv is a fixed list (no shell), the leading '-' is rejected above,
        # and every broker WRITE tool is denied in the same argv regardless of the prompt text.
        r = subprocess.run(read_only_cmd(PREFIX + request, a.max_turns, model=OPUS, effort="high"),  # NOSONAR S8705 — argv is a fixed list (no shell);
                           capture_output=True, text=True, timeout=a.timeout, cwd=a.cwd)  # NOSONAR
    except subprocess.TimeoutExpired:
        print(f"BROKER_READ_TIMEOUT after {a.timeout}s")
        return 124
    print(r.stdout)
    if r.returncode != 0 and r.stderr:
        print(r.stderr[-500:], file=sys.stderr)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
