#!/usr/bin/env python3
"""Tests for the broker deny-list and model pinning (no network, no Claude calls).

Guards the PR #6 review blocker: every order-placing tool the Robinhood connectors
expose (including the advanced-order pair) must be denied, and every claude -p
invocation built through read_only_cmd must pin the policy model/effort.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import broker_read as br  # noqa: E402
import rocky_consult as rocky  # noqa: E402

EXPECTED_WRITE_TOOLS = {
    "place_equity_order", "place_option_order", "place_crypto_order",
    "place_advanced_order", "cancel_advanced_order",
    "cancel_equity_order", "cancel_option_order", "cancel_crypto_order",
    "exercise_option", "cancel_option_exercise", "decline_trade_approval",
}


def test_denylist_covers_every_write_tool():
    missing = EXPECTED_WRITE_TOOLS - set(br.WRITE_TOOL_NAMES)
    assert not missing, f"write tools missing from deny-list: {sorted(missing)}"


def test_denylist_only_holds_write_tool_names():
    # Guards against someone "cleaning up" the tuple and dropping a place_/cancel_ entry.
    for t in br.WRITE_TOOL_NAMES:
        assert t.startswith(("place_", "cancel_", "exercise_", "decline_")), t


def test_both_server_prefixes_get_the_full_list():
    denied = set(br.BROKER_WRITE_TOOLS.split(","))
    for srv in br.SERVER_PREFIXES:
        for t in br.WRITE_TOOL_NAMES:
            assert f"{srv}{t}" in denied, f"{srv}{t} not denied"


def test_read_only_cmd_flags():
    cmd = br.read_only_cmd("hello", 12, model=br.OPUS, effort="high")
    assert cmd[cmd.index("--model") + 1] == br.OPUS
    assert cmd[cmd.index("--effort") + 1] == "high"
    assert set(cmd[cmd.index("--disallowedTools") + 1].split(",")) == set(br.DISALLOWED_TOOLS.split(","))
    assert "--dangerously-skip-permissions" in cmd


def test_local_file_write_tools_denied():
    # PR #6 review round 2 (Dec 12 2026): "read-only" callers must not keep
    # Claude Code's own file-writing tools — only Beta's order step may write.
    denied = set(br.DISALLOWED_TOOLS.split(","))
    missing = {"Write", "Edit", "MultiEdit", "NotebookEdit"} - denied
    assert not missing, f"file-writing tools missing from deny-list: {sorted(missing)}"


def test_rocky_uses_read_only_cmd_with_pinned_model():
    # rocky_consult must never rebuild the argv (PR #6 review): same helper, same deny-list,
    # plus per-call Bash denial (PR #6 llm review Dec 21 — Rocky reads Charlie's
    # agent-written proposal, same injection surface as the Judge).
    cmd = rocky.coach_cmd("hello")
    assert cmd[cmd.index("--model") + 1] == br.OPUS
    assert cmd[cmd.index("--effort") + 1] == "high"
    denied = set(cmd[cmd.index("--disallowedTools") + 1].split(","))
    base = set(br.DISALLOWED_TOOLS.split(","))
    assert denied == base | {"Bash"}, sorted(denied ^ (base | {"Bash"}))


def test_extra_disallowed_appends_without_touching_shared_list():
    # PR #6 llm review (Dec 18): the Judge denies Bash per-call on top of the
    # shared deny-list; other callers (and DISALLOWED_TOOLS itself) stay unchanged.
    base = set(br.DISALLOWED_TOOLS.split(","))
    assert "Bash" not in base
    cmd = br.read_only_cmd("hello", 12, model=br.OPUS, effort="high", extra_disallowed=("Bash",))
    denied = set(cmd[cmd.index("--disallowedTools") + 1].split(","))
    assert denied == base | {"Bash"}, sorted(denied ^ (base | {"Bash"}))


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(); print("✓", name)
            except Exception as e:  # noqa: BLE001
                fails += 1; print("✗", name, "→", type(e).__name__, str(e)[:300])
    sys.exit(1 if fails else 0)
