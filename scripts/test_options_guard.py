#!/usr/bin/env python3
"""Self-test for options_guard.check (no network, no ledger writes)."""
import sys
from datetime import date
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["ARENA_ACCOUNT_LAST4"] = "1234"      # test value; the real one never lives in this repo
import options_guard as g

g.month_used = lambda today=None: 0.0          # isolate from the real ledger
T = date(2026, 10, 23)
base = {"account": "1234", "ticker": "AMD", "quantity": 1, "type": "limit", "price": 2.40,
        "equity": 9692.16, "open_bets": 2, "catalyst_date": "2026-11-03"}
call = lambda k, s, e="2026-11-20": {"option_type": "call", "strike": k, "expiration": e, "side": s, "position_effect": "open"}
put = lambda k, s, e="2026-11-20": {"option_type": "put", "strike": k, "expiration": e, "side": s, "position_effect": "open"}

cases = [
    ("long call ok", {**base, "legs": [call(250, "buy")]}, True),
    ("call debit spread ok", {**base, "direction": "debit", "legs": [call(250, "buy"), call(270, "sell")]}, True),
    ("put debit spread ok", {**base, "direction": "debit", "legs": [put(220, "buy"), put(200, "sell")]}, True),
    ("naked short call", {**base, "legs": [call(250, "sell")]}, False),
    ("naked short put", {**base, "legs": [put(220, "sell")]}, False),
    ("credit call spread (strikes inverted)", {**base, "direction": "debit", "legs": [call(270, "buy"), call(250, "sell")]}, False),
    ("credit direction", {**base, "direction": "credit", "legs": [call(250, "buy"), call(270, "sell")]}, False),
    ("calendar (diff expiry)", {**base, "direction": "debit", "legs": [call(250, "buy", "2026-12-18"), call(250, "sell")]}, False),
    ("over 3% risk", {**base, "price": 3.00, "legs": [call(250, "buy")]}, False),
    ("6 contracts", {**base, "quantity": 6, "price": 0.40, "legs": [call(250, "buy")]}, False),
    ("4th bet", {**base, "open_bets": 3, "legs": [call(250, "buy")]}, False),
    ("expiry before catalyst+7", {**base, "legs": [call(250, "buy", "2026-11-06")]}, False),
    ("market order", {**base, "type": "market", "legs": [call(250, "buy")]}, False),
    ("wrong account", {**base, "account": "0000", "legs": [call(250, "buy")]}, False),
    ("SPCX", {**base, "ticker": "SPCX", "legs": [call(250, "buy")]}, False),
    ("exit always allowed", {**base, "open_bets": 9, "price": 9.0, "direction": "credit",
                             "legs": [{**call(250, "sell"), "position_effect": "close"}, {**call(270, "buy"), "position_effect": "close"}]}, True),
    # exits are never blocked by opening-order structure rules (PR #6 LLM review, Dec 29 2026):
    # market-order or type-less closes must PASS; the account check stays above the early-return.
    ("market close allowed", {**base, "type": "market", "price": 9.0,
                              "legs": [{**call(250, "sell"), "position_effect": "close"}]}, True),
    ("close without type allowed", {k: v for k, v in {**base, "price": 9.0,
                                                      "legs": [{**call(250, "sell"), "position_effect": "close"}]}.items() if k != "type"}, True),
    ("SPCX close allowed", {**base, "ticker": "SPCX", "price": 9.0,
                            "legs": [{**call(250, "sell"), "position_effect": "close"}]}, True),
    ("wrong-account close still BLOCKs", {**base, "account": "0000", "price": 9.0,
                                          "legs": [{**call(250, "sell"), "position_effect": "close"}]}, False),
    ("capitol spread 120d ok", {**base, "setup": "capitol_cluster", "filing_date": "2026-10-15", "direction": "debit",
                                "legs": [call(250, "buy", "2027-02-19"), call(270, "sell", "2027-02-19")]}, True),
    ("capitol single leg", {**base, "setup": "capitol_cluster", "filing_date": "2026-10-15",
                            "legs": [call(250, "buy", "2027-02-19")]}, False),
    ("capitol 60d too short", {**base, "setup": "capitol_cluster", "filing_date": "2026-10-15", "direction": "debit",
                               "legs": [call(250, "buy", "2026-12-18"), call(270, "sell", "2026-12-18")]}, False),
    ("capitol stale filing", {**base, "setup": "capitol_cluster", "filing_date": "2026-08-01", "direction": "debit",
                              "legs": [call(250, "buy", "2027-02-19"), call(270, "sell", "2027-02-19")]}, False),
    # ratio/backspread bypass (PR #6 LLM review, Oct 24 2026): a 1x2 leaves a naked short call
    ("1x2 ratio call spread", {**base, "direction": "debit",
                               "legs": [{**call(250, "buy"), "ratio_quantity": 1}, {**call(270, "sell"), "ratio_quantity": 2}]}, False),
    ("2x1 ratio (long-heavy)", {**base, "direction": "debit",
                                "legs": [{**call(250, "buy"), "ratio_quantity": 2}, {**call(270, "sell"), "ratio_quantity": 1}]}, False),
    ("explicit ratio 1 ok", {**base, "direction": "debit",
                             "legs": [{**call(250, "buy"), "ratio_quantity": 1}, {**call(270, "sell"), "ratio_quantity": "1"}]}, True),
    ("single leg ratio 3", {**base, "legs": [{**call(250, "buy"), "ratio_quantity": 3}]}, False),
    ("missing order type", {k: v for k, v in {**base, "legs": [call(250, "buy")]}.items() if k != "type"}, False),
]
fails = 0
for name, o, want in cases:
    errs = g.check(o, today=T)
    ok = (not errs) == want
    fails += not ok
    print(("✓" if ok else "✗"), name, "" if ok else f"→ {errs}")
# monthly cap
g.month_used = lambda today=None: 1300.0
errs = g.check({**base, "legs": [call(250, "buy")]}, today=T)
ok = any("monthly" in e for e in errs); fails += not ok
print(("✓" if ok else "✗"), "monthly $1,500 cap")
# unconfigured account fails closed (no env var, no state file)
import arena_account
from pathlib import Path
saved_env, saved_file, saved_fb = os.environ.pop("ARENA_ACCOUNT_LAST4"), arena_account.STATE_FILE, arena_account.FALLBACK_FILE
arena_account.STATE_FILE = arena_account.FALLBACK_FILE = Path("/nonexistent/arena_account_last4")
g.month_used = lambda today=None: 0.0
errs = g.check({**base, "legs": [call(250, "buy")]}, today=T)
ok = any("not configured" in e for e in errs); fails += not ok
print(("✓" if ok else "✗"), "unconfigured account BLOCKs")
os.environ["ARENA_ACCOUNT_LAST4"], arena_account.STATE_FILE, arena_account.FALLBACK_FILE = saved_env, saved_file, saved_fb
# malformed order JSON must print BLOCK (exit 2), never a bare traceback (PR #6 LLM review, Dec 15 2026)
import json as _json, subprocess as _sp, tempfile as _tf
_bad_dir = Path(_tf.mkdtemp())
for _name, _order in [("non-integer quantity", {**base, "quantity": "lots", "legs": [call(250, "buy")]}),
                      ("spread leg missing strike", {**base, "direction": "debit",
                                                     "legs": [dict(call(250, "buy"), strike=None),
                                                              dict(call(270, "sell"), strike=None)]})]:
    _f = _bad_dir / "bad.json"
    _f.write_text(_json.dumps(_order))
    _r = _sp.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "options_guard.py"),
                  "check", "--order", str(_f)], capture_output=True, text=True)
    ok = _r.returncode == 2 and _r.stdout.startswith("BLOCK — malformed order JSON")
    fails += not ok
    print(("✓" if ok else "✗"), _name, "" if ok else f"→ rc={_r.returncode} out={_r.stdout!r} err={_r.stderr[:160]!r}")
# unparseable JSON text
_f = _bad_dir / "bad.json"; _f.write_text("{not json")
_r = _sp.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "options_guard.py"),
              "check", "--order", str(_f)], capture_output=True, text=True)
ok = _r.returncode == 2 and _r.stdout.startswith("BLOCK — malformed order JSON")
fails += not ok
print(("✓" if ok else "✗"), "unparseable JSON file", "" if ok else f"→ rc={_r.returncode} out={_r.stdout!r} err={_r.stderr[:160]!r}")
print(f"\n{len(cases)+5-fails}/{len(cases)+5} passed")
sys.exit(1 if fails else 0)
