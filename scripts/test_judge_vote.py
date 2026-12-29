#!/usr/bin/env python3
"""Tests for the risk-tiered Judge runner (no network, no Claude calls).

A fake Judge script stands in for `claude -p`; per-run behaviour is scripted with
FAKE_PLAN = {"r1": ["garbage", "approve"], ...} (one action per attempt).
"""
import json, os, random, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "judge_vote.py"
sys.path.insert(0, str(HERE))
import judge_vote as jv  # noqa: E402

FAKE = r'''
import json, os, re, sys, time
from pathlib import Path
args = sys.argv[1:]; model = args[args.index("--model") + 1]; prompt = args[-1]
st = Path(os.environ["FAKE_DIR"])
if prompt.startswith("Preflight"):
    pc = st / "preflight.n"; n = int(pc.read_text()) if pc.exists() else 0; pc.write_text(str(n + 1))
    after = os.environ.get("FAKE_FABLE_DOWN_AFTER")
    down = os.environ.get("FAKE_FABLE_DOWN") or (after is not None and n >= int(after))
    print("model unavailable" if down and "fable" in model else "OK"); sys.exit(0)
rid = re.search(r'"run_id": "([^"]+)"', prompt).group(1)
key = rid.rsplit("-", 1)[-1]
cnt = st / (rid + ".n"); n = int(cnt.read_text()) if cnt.exists() else 0; cnt.write_text(str(n + 1))
with (st / "calls.log").open("a") as f: f.write(f"{model} {key}\n")
plan = json.loads(os.environ.get("FAKE_PLAN", "{}")).get(key, ["approve"])
act = plan[min(n, len(plan) - 1)]
v = lambda x: json.dumps({"run_id": rid, "vote": x, "reason": "fake " + x})
if act in ("approve", "reject"): print("analysis ...\n" + v(act))
elif act == "dup": print(v("approve") + "\n" + v("approve"))
elif act == "conflict": print(v("approve") + "\n" + v("reject"))
elif act == "garbage": print("VOTE | AMD | APPROVED | old format")
elif act == "wrongid": print(json.dumps({"run_id": "someone-else", "vote": "approve", "reason": "r"}))
elif act == "sleep": time.sleep(3)
elif act == "rcfail": print(v("approve")); sys.exit(1)
'''
STOCK = ["--ticker", "MSFT", "--instrument", "stock", "--notional", "900"]
OPTION = ["--ticker", "AMD", "--instrument", "option"]


def run(args, plan=None, fable_down=False, fable_down_after=None,
        queue="## THESIS SUBMISSION — Beta — AMD (PENDING)\nbuy shares\n",
        config=None, raw_config=None, shadow="0", seed_trades=0, write_config=True, grace=None):
    d = Path(tempfile.mkdtemp())
    (d / "fake.py").write_text(FAKE)
    (d / "queue.md").write_text(queue)
    if write_config:
        (d / "cfg.json").write_text(raw_config if raw_config is not None else json.dumps(config or {}))
    if seed_trades:
        (d / "votes").mkdir()
        (d / "votes" / "trades.jsonl").write_text("".join(
            json.dumps({"tier": "high", "split": False, "failover": False}) + "\n" for _ in range(seed_trades)))
    env = {**os.environ, "FAKE_DIR": str(d), "FAKE_PLAN": json.dumps(plan or {})}
    if fable_down:
        env["FAKE_FABLE_DOWN"] = "1"
    if fable_down_after is not None:
        env["FAKE_FABLE_DOWN_AFTER"] = str(fable_down_after)
    cmd = [sys.executable, str(RUNNER), *args, "--queue", str(d / "queue.md"), "--votes-dir", str(d / "votes"),
           "--config", str(d / "cfg.json"), "--judge-cmd", f"{sys.executable} {d / 'fake.py'}",
           "--run-timeout", "2", "--shadow-rate", shadow]
    if grace is not None:
        cmd += ["--shadow-grace", str(grace)]
    p = subprocess.run(cmd, capture_output=True, text=True, env=env)
    calls = (d / "calls.log").read_text().split("\n") if (d / "calls.log").exists() else []
    trades = [json.loads(l) for l in (d / "votes" / "trades.jsonl").read_text().splitlines()] \
        if (d / "votes" / "trades.jsonl").exists() else []
    return p, [c for c in calls if c], trades, d


def test_routine_stock_one_opus_run():
    p, calls, t, _ = run(STOCK)
    assert p.returncode == 0 and "MSFT: APPROVED" in p.stdout, p.stdout + p.stderr
    assert calls == ["claude-opus-5-5 r1"], calls
    assert t[-1]["tier"] == "routine" and t[-1]["runs_required"] == 1


def test_option_three_fable_runs_unanimous():
    p, calls, t, _ = run(OPTION)
    assert p.returncode == 0 and "AMD: APPROVED" in p.stdout, p.stdout
    assert sorted(calls) == ["claude-fable-5-1 r1", "claude-fable-5-1 r2", "claude-fable-5-1 r3"], calls
    assert t[-1]["tier"] == "high" and t[-1]["valid_votes"] == 3


def test_duplicate_vote_line_is_not_a_rejection():
    """The Oct 24 bug: a repeated vote line turned 3/3 approvals into REJECTED (4/3)."""
    p, _, t, _ = run(OPTION, plan={"r2": ["dup"]})
    assert p.returncode == 0 and "AMD: APPROVED" in p.stdout, p.stdout
    assert t[-1]["approvals"] == 3


def test_conflicting_vote_rerun_once_then_reject():
    p, calls, _, _ = run(OPTION, plan={"r2": ["conflict", "conflict"]})
    assert p.returncode == 2 and "AMD: REJECTED" in p.stdout and "conflicting" in p.stdout, p.stdout
    assert calls.count("claude-fable-5-1 r2") == 2, calls


def test_malformed_then_valid_on_rerun_counts():
    p, calls, _, _ = run(OPTION, plan={"r1": ["garbage", "approve"]})
    assert p.returncode == 0 and "AMD: APPROVED" in p.stdout, p.stdout
    assert calls.count("claude-fable-5-1 r1") == 2


def test_wrong_run_id_is_invalid():
    p, _, _, _ = run(STOCK, plan={"r1": ["wrongid", "wrongid"]})
    assert p.returncode == 2 and "wrong run_id" in p.stdout, p.stdout


def test_one_reject_is_logged_as_split():
    p, _, t, _ = run(OPTION, plan={"r3": ["reject"]})
    assert p.returncode == 2 and "SPLIT" in p.stdout, p.stdout
    assert t[-1]["split"] is True and t[-1]["approvals"] == 2


def test_two_approve_one_invalid_counts_as_split():
    p, _, t, _ = run(OPTION, plan={"r3": ["garbage", "garbage"]})
    assert p.returncode == 2 and t[-1]["split"] is True and t[-1]["invalid_runs"] == 1, t


def test_fable_unavailable_fails_over_to_opus_three_runs():
    p, calls, t, _ = run(OPTION, fable_down=True)
    assert p.returncode == 0 and "FAILOVER" in p.stdout, p.stdout
    assert sorted(calls) == ["claude-opus-5-5 r1", "claude-opus-5-5 r2", "claude-opus-5-5 r3"], calls
    assert t[-1]["failover"] is True and t[-1]["runs_required"] == 3


def test_fable_dying_mid_run_reruns_on_opus():
    """Preflight passes, then Fable stops answering: the failed run's re-run uses Opus."""
    p, calls, t, _ = run(OPTION, plan={"r2": ["sleep", "approve"]}, fable_down_after=1)
    assert p.returncode == 0 and "Opus failover" in p.stdout and "FAILOVER" in p.stdout, p.stdout
    assert "claude-fable-5-1 r2" in calls and "claude-opus-5-5 r2" in calls, calls
    assert t[-1]["failover"] is True


def test_failover_skips_shadow_and_logs_why():
    _, calls, t, _ = run(OPTION, fable_down=True, shadow="1")
    assert not any("shadow" in c for c in calls) and t[-1]["shadow"] == "skipped (failover)", (calls, t)


def test_option_terms_in_thesis_force_high_tier():
    q = "## THESIS SUBMISSION — Beta — AMD (PENDING)\nBuy the AMD 250/260 call debit spread, expiration Nov 20\n"
    _, calls, t, _ = run(["--ticker", "AMD", "--instrument", "stock", "--notional", "500"], queue=q)
    assert t[-1]["tier"] == "high" and len(calls) == 3, (t, calls)


def test_option_terms_without_pending_tag_still_escalate():
    q = "## THESIS SUBMISSION — Beta — AMD\nBuy the AMD 250/260 call debit spread, expiration Nov 20\n"
    _, calls, t, _ = run(["--ticker", "AMD", "--instrument", "stock", "--notional", "500"], queue=q)
    assert t[-1]["tier"] == "high" and len(calls) == 3, (t, calls)


def test_compact_option_notation_forces_high_tier():
    q = "## THESIS SUBMISSION — Beta — AMD (PENDING)\nBuy 1 AMD 250C 11/20\n"
    _, calls, t, _ = run(["--ticker", "AMD", "--instrument", "stock", "--notional", "500"], queue=q)
    assert t[-1]["tier"] == "high" and len(calls) == 3, (t, calls)


def test_timeout_rejects_after_one_rerun():
    p, calls, _, _ = run(STOCK, plan={"r1": ["sleep", "sleep"]})
    assert p.returncode == 2 and "timeout" in p.stdout, p.stdout
    assert calls.count("claude-opus-5-5 r1") == 2


def test_time_sensitive_timeout_rejects_without_rerun():
    p, calls, _, _ = run(STOCK + ["--time-sensitive"], plan={"r1": ["sleep", "approve"]})
    assert p.returncode == 2 and "time-sensitive" in p.stdout, p.stdout
    assert calls.count("claude-opus-5-5 r1") == 1, calls


def test_nonzero_exit_vote_is_invalid():
    """A claude process that crashes after printing a valid-looking vote must not count."""
    p, calls, _, _ = run(STOCK, plan={"r1": ["rcfail", "rcfail"]})
    assert p.returncode == 2 and "exited 1" in p.stdout, p.stdout
    assert calls.count("claude-opus-5-5 r1") == 2


def test_stock_without_notional_is_logged_reject():
    p, calls, t, _ = run(["--ticker", "MSFT", "--instrument", "stock"])
    assert p.returncode == 2 and "MSFT: REJECTED" in p.stdout and "--notional" in p.stdout, p.stdout
    assert calls == [] and t[-1]["tier"] == "error"


def test_zero_or_negative_notional_is_logged_reject():
    for n in ("0", "-500"):
        p, calls, t, _ = run(["--ticker", "MSFT", "--instrument", "stock", "--notional", n],
                             config={"high_risk_notional_usd": 2500})
        assert p.returncode == 2 and "MSFT: REJECTED" in p.stdout and "--notional" in p.stdout, p.stdout
        assert calls == [] and t[-1]["tier"] == "error"


def test_echoed_prompt_template_is_not_a_vote():
    tmpl = json.dumps({"run_id": "x-r1", "vote": "approve or reject", "reason": "<one sentence>"})
    real = json.dumps({"run_id": "x-r1", "vote": "approve", "reason": "ok"})
    assert jv.parse_vote("I must end with " + tmpl + "\n" + real, "x-r1") == ("approve", "ok", None)
    assert jv.parse_vote(tmpl, "x-r1")[2] == "missing or malformed JSON vote"


def test_malformed_config_is_logged_reject():
    p, calls, t, _ = run(OPTION, raw_config="{not json")
    assert p.returncode == 2 and "AMD: REJECTED" in p.stdout and "config" in p.stdout, p.stdout
    assert calls == [] and t[-1]["final"] == "REJECTED"


def test_missing_config_is_logged_reject():
    # an absent config used to fall back to {} — silently disabling the size tier
    p, calls, t, _ = run(OPTION, write_config=False)
    assert p.returncode == 2 and "AMD: REJECTED" in p.stdout and "config" in p.stdout, p.stdout
    assert calls == [] and t[-1]["final"] == "REJECTED" and t[-1]["tier"] == "error"


def test_shadow_is_logged_and_non_voting():
    p, calls, _, d = run(OPTION, plan={"shadow": ["reject"]}, shadow="1")
    assert p.returncode == 0 and "AMD: APPROVED" in p.stdout and "DISAGREES" in p.stdout, p.stdout
    assert "claude-opus-5-5 shadow" in calls
    s = [json.loads(l) for l in (d / "votes" / "shadow.jsonl").read_text().splitlines()]
    assert s[-1]["agree"] is False and s[-1]["fable_final"] == "APPROVED"


def test_shadow_not_scored_when_a_fable_run_is_invalid():
    """A transport-killed panel must not count as an Opus disagreement (PR #6 LLM review, Dec 15 2026)."""
    p, _, t, d = run(OPTION, plan={"r3": ["garbage", "garbage"], "shadow": ["approve"]}, shadow="1")
    assert p.returncode == 2 and "DISAGREES" not in p.stdout, (p.stdout, p.stderr)
    assert t[-1]["invalid_runs"] == 1 and t[-1]["final"] == "REJECTED", t
    s = [json.loads(l) for l in (d / "votes" / "shadow.jsonl").read_text().splitlines()]
    assert s[-1]["agree"] is None and s[-1]["invalid_panel"] is True, s
    assert s[-1]["opus_vote"] == "approve" and s[-1]["fable_final"] == "REJECTED", s


def test_shadow_sampling_is_about_ten_percent():
    rnd = random.Random(7)  # noqa: S311 — deterministic test sampling
    hits = sum(jv.shadow_sampled(0.10, rnd.random) for _ in range(20000))
    assert 0.09 < hits / 20000 < 0.11, hits


def test_hung_shadow_is_killed_and_never_delays_the_verdict():
    """PR #6 llm review (Dec 28 2026): a hung shadow used to hold the verdict for up to
    two full run timeouts. With the wait bounded it must be killed and logged as a
    timed-out comparison instead — the verdict and the process leave immediately."""
    t0 = time.time()
    p, _, t, d = run(OPTION, plan={"shadow": ["sleep"]}, shadow="1", grace="0")
    wall = time.time() - t0
    assert p.returncode == 0 and "AMD: APPROVED" in p.stdout, p.stdout + p.stderr
    assert t[-1]["shadow"] == "timed out (order not delayed)", t[-1]
    s = [json.loads(l) for l in (d / "votes" / "shadow.jsonl").read_text().splitlines()]
    assert s[-1]["agree"] is None and "killed" in s[-1]["invalid"], s
    assert s[-1]["fable_final"] == "APPROVED" and s[-1]["opus_vote"] is None, s
    # the fake shadow sleeps 3 s and every judge attempt burns the 2 s run-timeout; a
    # process that still waited for it (or for a killed attempt's re-run) blows past this
    assert wall < 2.5, f"verdict process waited {wall:.1f}s for the shadow"


def test_time_sensitive_shadow_gets_zero_grace():
    """An order that cannot wait (Beta passes --time-sensitive) never pays for the shadow."""
    p, _, t, d = run(OPTION + ["--time-sensitive"], plan={"shadow": ["sleep"]}, shadow="1")
    assert p.returncode == 0 and "AMD: APPROVED" in p.stdout, p.stdout + p.stderr
    assert t[-1]["shadow"] == "timed out (order not delayed)", t[-1]
    s = [json.loads(l) for l in (d / "votes" / "shadow.jsonl").read_text().splitlines()]
    assert s[-1]["agree"] is None and "0s grace" in s[-1]["invalid"], s


def test_size_threshold_escalates_stock():
    p, calls, t, _ = run(["--ticker", "MSFT", "--instrument", "stock", "--notional", "3000"],
                         config={"high_risk_notional_usd": 2500})
    assert t[-1]["tier"] == "high" and len(calls) == 3 and "threshold" in p.stdout, (t, p.stdout)


def test_report_counts_splits():
    _, _, _, d = run(OPTION, plan={"r3": ["reject"]})
    r = subprocess.run([sys.executable, str(RUNNER), "--report", "--votes-dir", str(d / "votes")],
                       capture_output=True, text=True)
    assert "High-risk trades judged: 1 · splits 1 (100%)" in r.stdout, r.stdout


def test_milestone_announced_once():
    p, _, _, d = run(OPTION, seed_trades=49)
    assert "MILESTONE — REPORT TO JOHN: 50 high-risk trades" in p.stdout, p.stdout
    assert (d / "votes" / "milestones.json").exists()
    env = {**os.environ, "FAKE_DIR": str(d), "FAKE_PLAN": "{}"}
    p2 = subprocess.run([sys.executable, str(RUNNER), *OPTION, "--queue", str(d / "queue.md"),
                         "--votes-dir", str(d / "votes"), "--config", str(d / "cfg.json"),
                         "--judge-cmd", f"{sys.executable} {d / 'fake.py'}", "--run-timeout", "2",
                         "--shadow-rate", "0"], capture_output=True, text=True, env=env)
    assert "MILESTONE" not in p2.stdout and "High-risk trades judged: 51" in p2.stdout, p2.stdout


def test_judge_cmd_denies_bash():
    # PR #6 llm review (Dec 18): the Judge reads thesis_queue.md, which Beta writes —
    # an injected thesis must not be able to tell the Judge to shell out. Bash is
    # denied per-call on top of the shared deny-list; the model pin still applies.
    import broker_read as br
    cmd = jv.build_cmd(jv.OPUS, "prompt text", "")
    denied = set(cmd[cmd.index("--disallowedTools") + 1].split(","))
    assert "Bash" in denied and denied >= set(br.DISALLOWED_TOOLS.split(",")), sorted(denied)
    assert cmd[cmd.index("--model") + 1] == jv.OPUS and cmd[cmd.index("--effort") + 1] == "high"


def test_premium_line_injected_and_fail_closed():
    # The runner computes the month figure — with Bash denied the Judge cannot
    # run options_guard.py month itself. An unreadable ledger must say REJECT.
    saved = jv.month_used
    try:
        jv.month_used = lambda today=None: 300.0
        line = jv.premium_line()
        assert "$300.00" in line and "1,500" in line, line
        def boom(today=None):
            raise ValueError("corrupt ledger")
        jv.month_used = boom
        line = jv.premium_line()
        assert "UNAVAILABLE" in line and "REJECT" in line, line
        assert jv.PROMPT.format(ticker="X", queue="q", label="l", run_id="r", premium_line=line)
    finally:
        jv.month_used = saved


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(); print("✓", name)
            except Exception as e:  # noqa: BLE001
                fails += 1; print("✗", name, "→", type(e).__name__, str(e)[:300])
    sys.exit(1 if fails else 0)
