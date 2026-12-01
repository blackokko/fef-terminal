# 14–21 DTE swing engine — isolated development observer

**NOT an order runner.** No broker orders are submitted, modified, or cancelled.
This branch adds a standalone read-only TWS observer; the existing sidecar,
portfolio executor, and broker trading paths are unchanged. Shadow fills are
hypothetical bid/ask marks, not IBKR paper fills or profitability evidence.

## First smoke test (Windows PowerShell)

From the repository root, with the existing sidecar virtual environment and
TWS logged into the paper account, use an unused positive API client ID and
your exact DU account. Keep the state file outside the repository.

    .\sidecar\.venv\Scripts\python.exe -m unittest discover -s sidecar/scripts/research -p "test_swing14_21*.py" -v
    .\sidecar\.venv\Scripts\python.exe sidecar/scripts/research/swing14_21_shadow.py --paper-account DU_REPLACE --client-id 197 --state "D:\fef-data\swing14_21\shadow.json"

Replace DU_REPLACE with the actual paper account ID and 197 if it is already
in use. Do not paste account IDs or state files into GitHub. TWS must accept
local socket API connections on 7497 and provide real-time SPY equity and
option bid/ask data and model deltas. The observer requests only live data.
The script refuses an account list other than exactly the expected DU account.
It will not fall back to port 7496 or delayed data. No changes to TWS settings,
auto-trade controls, or launchers are required.

Add --watch to repeat every five minutes (minimum interval 120 seconds).
Observation window is 10:00–15:30 ET, weekdays; market holidays/early closes
are not yet explicitly modeled, and quotes must be usable. Stop with Ctrl-C.
If a process is forcibly killed and leaves a .lock file, first confirm no
observer is running, then remove only that lock and restart. Preserve the JSON
ledger. OPEN/MARK/TP/STOP/CLOCK/UNPRICED are simulated lifecycle events; they
will never appear as broker orders in TWS.

## Frozen-for-smoke-test conventions, not approved trading rules

- SPY, 14–21 calendar DTE, nearest 18; up to 32 nearby strikes in the chain.
- Four verticals, iron condor, long straddle and long strangle. Same-expiry
  qualified legs; nearest delta within 0.10 of target (0.20 credit short,
  0.50 debit long, 0.25 strangle), exact $5 wings, ATM straddle.
- Bid/ask crossing arithmetic, hypothetical $2 per leg round-trip friction;
  reject stale (>60s), non-live, crossed, zero or relatively wide leg quotes.
- Independent counterfactual one-combo books, not a diversified capital pool.
  Maximum hypothetical expiry loss $500 per candidate including fees;
  expensive structures may never qualify. No assignment model or portfolio
  stress-risk bound yet.
- First eligible observation while flat, at most once per structure per day;
  no directional, IV, trend or regime selector yet. These scheduled entries
  provide an exit-management baseline, not seven proven strategies.
- First observed mark at +50% of entry premium magnitude, loss of 50% of
  modeled expiry risk, or after five calendar days / <=5 remaining DTE.
  No assumed barrier fills, rolling, expiry settlement, assignment, or
  imputed P&L on missing prices. Unresolved expired positions stay unpriced.
- Persist state atomically; a separate lock prevents two observers using one
  state file. Never sum independently modeled books into a portfolio return.

## Before an actual paper-order runner

Read AGENTS.md and the private research registry's closed doors and corrections.
Inventory actual historical data and duplicate studies before locking a
new-tenor test. Pre-register a distinct 14–21 DTE primary versus existing
tenor, matched random entries and identical exposure/exit controls. Include
realistic option fills, calendar overlaps, flat days, early assignment,
missing quotes, commission stress, clustered inference, MDE, search haircut,
book-fit and a prospective kill rule. Rule D governs any paper-order promotion.
Do not reopen failed configurations without new evidence.

After qualification, integrate with the existing reviewed independent runner,
not the intraday watcher. Require exact DU account/port allowlist, default
disarmed, standard deliverables, qualified conIds, market-session calendar,
real quote provenance, combo limits, durable unique orderRef, aggregate risk
and margin caps, partial-fill and assignment reconciliation, exit availability
under entry caps, and independent review. Do not deploy while the terminal
is running; full suites green and operator merge required.

## Verification limitations

17 isolated synthetic tests passed locally on the implementation draft.
Full FEF suite and TWS integration have not been run. Ticker receipt timestamps
do not establish independent exchange timestamps for both NBBO sides; actual
data entitlements, option chain coverage, IBKR API behavior, quote pacing,
and matching to actual fills remain to be checked. The observer's bounded
strike window and risk cap can prevent otherwise available structures.
No historical expectancy, fill quality, paper execution, allocation, or
live-money readiness is established. Existing portfolio and trading strategy
settings were not changed.
