---
name: post-impl
description: >-
  Post-implementation quality gate. Run after completing any WP or feature
  implementation. Executes simplify review, code-validator review, documentation
  update check, and captures learnings for self-improvement. Invoke proactively
  when implementation work is declared complete.
version: 1.0.0
---

# Post-Implementation Quality Gate

This skill runs a 4-phase quality check after implementation completes.
Each phase is mandatory. Do not skip phases.

## When to run

Invoke this skill when:
- A work package (WP) implementation is complete
- A feature or significant code change is finished
- The user says "done" or "finished" after implementation work
- Tests pass and the implementation appears complete

## Phase 1: Simplify Review

Run the built-in `simplify` skill methodology (or invoke it directly):

1. Run `git diff` to identify changed files
2. Launch 3 parallel review agents (reuse, quality, efficiency) via the Task tool
3. Aggregate findings and fix each issue directly
4. Re-run tests to confirm fixes don't break anything

If the simplify skill is already active, skip this phase (it was already done).

## Phase 2: Code Validator Review

Launch the `code-validator` droid via the Task tool:

```
Task(subagent_type="code-validator", description="Validate <feature name>",
     prompt="Review the changes in <commit range or files>. Implementation: <description>")
```

The droid will report findings. Fix all BLOCKING and HIGH findings before
proceeding. MEDIUM and LOW findings should be fixed if time permits.

After fixing, re-run tests.

## Phase 3: Documentation Update

Check if documentation needs updating:

1. **IMPLEMENTATION_STATUS.md**: Is the WP status accurate?
2. **DATA_CONTRACT.md**: Did schema/data contracts change?
3. **RUNBOOK.md**: Are there new commands, paths, or procedures?
4. **ADR.md**: Were architectural decisions made or changed?
5. **README.md**: Does the layout/environment section need updates?

Update only what changed. Do not create documentation that wasn't requested.

## Phase 4: Capture Learnings (Self-Improvement)

After all fixes are applied and tests pass, capture what was learned:

1. **Review what went wrong or took extra time**:
   - Did a bug get caught in review that should have been caught in implementation?
   - Was a convention violated that should be documented?
   - Was a pattern discovered that should be reused?

2. **If learnings were found, update this skill file**:
   Add new items to the "Project Conventions" section below. Each convention
   should be:
   - Concrete (specific rule, not vague advice)
   - Actionable (something to check or do)
   - Based on a real issue found during review

3. **Format for new conventions**:

   ```markdown
   - [YYYY-MM-DD] **Rule name**: Description. Source: WP that discovered it.
   ```

## Project Conventions (accumulated)

These conventions were discovered during post-impl reviews. Both the implementer
and the code-validator droid should enforce them.

### Code conventions
- [2026-07-20] **Japanese code documentation**: Write code comments and docstrings in Japanese. Keep identifiers, external specification names, and code examples unchanged when translation would reduce precision. Source: WP3 user review follow-up.
- [2026-07-20] **Ruff validation**: Run `python -m ruff check .` and `python -m ruff format --check .` together with pytest before completing implementation. Source: WP3 user review follow-up.
- [2026-07-20] **Integer-only quantities**: All share quantities (intents, orders, fills, positions) must be `int` with `CHECK (typeof(qty)='integer' AND qty > 0)` at DB level and `_validate_qty()` at Python level. `bool` must be explicitly excluded since `isinstance(True, int)` is True. Source: WP3.5 implementation.
- [2026-07-20] **Symbol normalization at input boundaries**: All symbol inputs must pass through `normalize_symbol()` before DB write. The canonical form is `US.<TICKER>`. Blocklist comparison uses `ticker_root()` to strip the prefix. Source: WP3.5 implementation.
- [2026-07-20] **Atomic fill recording**: Use `record_fill()` as the standard API for applying fills. It wraps fill insert, position update, order status, and intent status transition in a single `BEGIN IMMEDIATE` transaction. Overfill and oversell checks must be inside the transaction. Source: WP3.5 review finding (MEDIUM).
- [2026-07-20] **Avoid duplicating position update logic**: `apply_fill_to_position()` should delegate to `_apply_fill_to_position_tx()` after normalization/validation, not duplicate the SQL. Source: WP3.5 simplify review.
- [2026-07-20] **Extract shared SUM queries**: When the same aggregate query appears in multiple methods (e.g. cumulative fill sum in `get_fill_progress` and `record_fill`), extract a private helper (`_sum_filled_qty`). Source: WP3.5 simplify review.
- [2026-07-20] **Index foreign key join columns**: Add indexes on FK columns used in JOIN/WHERE (e.g. `fills.order_id`, `orders.intent_id`) to avoid SCAN on growing tables. Source: WP3.5 efficiency review.
- [2026-07-09] **Config loaders centralized**: All file-loading functions (load_config, load_blocklist, load_holidays) belong in `config.py`, not scattered across modules. Source: WP1 simplify review.
- [2026-07-09] **Cache hot-path file reads**: Use `@lru_cache` for functions that read config/holiday/blocklist files, since they are called repeatedly in the Runtime loop. Source: WP1 efficiency review.
- [2026-07-09] **Consistent timezone API**: Use `ZoneInfo` for all timezone objects, not the legacy `timezone(timedelta(...))` API. Source: WP1 quality review.
- [2026-07-09] **NamedTuple for constant sets**: When multiple dicts share the same keys with derivable relationships (e.g. DST/STD market hours), use `NamedTuple` and derive the dependent set from the base set. Source: WP1 quality review.
- [2026-07-09] **Weekday checks on trade_date**: When checking if it's a weekday, check the trade_date (not the raw JST datetime), because Saturday morning JST belongs to Friday's session. Source: WP1 correctness bug found in review.

### Test conventions
- [2026-07-09] **Use pytest.raises**: Never use manual `try/except/assert False` patterns for testing exceptions. Always use `pytest.raises`. Source: WP1 quality review.
- [2026-07-09] **Parametrize data-driven tests**: When multiple test functions share the same body with different inputs/outputs, use `@pytest.mark.parametrize`. Source: WP1 quality review.
- [2026-07-09] **Test Saturday morning sessions**: Session tests must cover Saturday 00:00-06:00 JST (maps to Friday's trade_date) as an edge case. Source: WP1 correctness bug found in review.

### Architecture conventions
- [2026-07-09] **CLI main()**: `parser.parse_known_args(argv)` already handles `None` (defaults to `sys.argv[1:]`), so do not add a conditional branch for it. Source: WP1 quality review.
- [2026-07-09] **CLI nested subparsers**: When using nested subparsers (e.g. `trade-core ledger init`), the intermediate parser does not set `func` by default. Check `getattr(args, 'func', None)` before calling it, or use `required=True` on add_subparsers. Source: WP2 code-validator review.
- [2026-07-09] **Oversell must raise**: In position management, SELL qty > position qty is an error (long-only system), not a silent close. Always raise ValueError when `new_qty < 0`. Source: WP2 code-validator HIGH finding.
- [2026-07-09] **State machine test coverage**: When implementing a state machine, write a parametrized test covering ALL valid and ALL invalid transitions, not just a few representative ones. Source: WP2 code-validator review.
- [2026-07-09] **Test all error paths**: Every `raise ValueError` in repository/business logic must have a corresponding test. Source: WP2 code-validator review.
- [2026-07-09] **Test all public methods**: Every public method in a repository/service class must have at least one test. No method should be left untested even if it seems trivial (INSERT/SELECT). Source: WP2 coverage gap analysis.
- [2026-07-09] **Test boundary values**: For time/status/quantity logic, test exact boundaries (e.g. 23:29 vs 23:30 for RTH start), not just representative values. Source: WP2 coverage gap analysis.
- [2026-07-09] **Test env var overrides**: Config functions with env var fallbacks must be tested with monkeypatch to verify the override path works. Source: WP2 coverage gap analysis.
- [2026-07-09] **Test CLI exit codes**: CLI entry points must be tested for all branches: no-args, known command, unknown command (SystemExit), and nested subcommand fallback. Source: WP2 coverage gap analysis.
- [2026-07-10] **Domain constants as single source of truth**: When domain types (enums, priority constants) are defined in `domain/`, all other layers (repository, runtime, CLI) must import from there, not hardcode string literals. Source: WP3 simplify review (reuse + quality).
- [2026-07-10] **str-Enum for string constants**: Use `class X(str, Enum)` (not plain class with str attributes) for all domain string constants, matching the existing `MarketStatus(str, Enum)` pattern. `str, Enum` gives `Side.BUY == "BUY"` for free. Source: WP3 quality review.
- [2026-07-10] **Module-level sentinels for hot-path defaults**: For pure functions called per-cycle, use module-level `frozenset()` sentinels for default collection arguments instead of `arg or set()` which allocates per call. Source: WP3 efficiency review.
- [2026-07-10] **Guard division parameters**: Pure functions with division must guard ALL divisors (`<= 0` check), not just the most obvious one. E.g. `max_qty_for_buy` must guard `entry_price`, `portfolio_value`, AND `hard_dd`. Source: WP3 code-validator review.
- [2026-07-10] **Package re-exports**: Domain packages should re-export public types from `__init__.py` so callers can `from trade_core.domain import Intent` instead of deep imports. Source: WP3 quality review.

## Completion

After all 4 phases:
1. Run `pytest -q` to confirm all tests pass
2. Summarize what was fixed/updated in 2-4 sentences
3. Report any conventions added to this skill
