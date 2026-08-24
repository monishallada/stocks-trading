# quant-engine

Research and execution engine for a multiday swing options strategy: 2-10 day
holds on volatile US equities, single-leg long calls and puts, strikes chosen by
delta target and expiries by a multiple of the predicted holding period.

**This repository currently contains the scaffold and domain types only.** There
is no data ingestion, no strategy, no sizing, and no execution. Every extension
point is a stub that raises `NotImplementedError` naming the phase that will
fill it in.

---

## Architecture

The engine is one alpha pipeline with two deployment postures. A *mode* changes
risk and sizing numbers and nothing else, so a result observed in `competition`
and a result observed in `live_real` differ only in the ways the config file
makes explicit.

```
                   config/base.yaml
                          |
                          v
       config/modes/{backtest,paper,competition,live_real}.yaml
                          |
                environment (QUANT_*)  ->  CLI (--set k=v)
                          |
                          v
                     AppConfig  ------------------+
                          |                       |
   .env ---> Secrets -----+                       |
                          |                       |
                          v                       v
   data -> universe -> features -> labeling -> models -> regime
                                                            |
                                                            v
                                                        signals
                                                            |
                                             portfolio  <---+---> risk
                                                            |
                                                    options selection
                                                            |
                                                        execution
                                                       /          \
                                          BacktestBroker        AlpacaBroker
```

### Packages

| Package | Responsibility |
| --- | --- |
| `src/data` | Provider clients and provenance-tagged readers (ThetaData, FMP, Alpaca) |
| `src/universe` | Tradable-universe construction and membership history |
| `src/features` | Point-in-time feature engineering |
| `src/labeling` | Forward-return labels and sample weights |
| `src/models` | Model training, persistence, inference |
| `src/regime` | Regime detection and regime-conditioned gating |
| `src/signals` | Alpha construction and cross-sectional ranking |
| `src/portfolio` | Sizing and portfolio construction |
| `src/risk` | Exposure caps, cluster limits, drawdown halts |
| `src/options` | Chain selection, greeks, delta/DTE targeting |
| `src/execution` | Domain types, `BrokerAdapter` protocol, broker adapters |
| `src/backtest` | Event-driven simulation harness |
| `src/validation` | Walk-forward validation and leakage checks |
| `src/monitoring` | Structured logging, redaction, correlation ids |
| `src/config.py` | Layered configuration and secret loading |

### Design commitments

These are enforced by validation and tests, not by convention.

- **Money is `Decimal`.** Monetary fields *reject* `float` inputs rather than
  coercing them. A binary float cannot represent `4.27` exactly, and the error
  compounds silently until a P&L reconciliation months later.
- **Time is timezone-aware UTC.** Naive datetimes are rejected at validation;
  aware datetimes in other zones are normalised to UTC.
- **Domain objects are frozen.** A `Quote` handed to a sizing routine cannot be
  mutated underneath it.
- **`extra="forbid"` everywhere.** A typo in a yaml key is a startup failure,
  not a setting that silently does nothing.
- **Secrets have nowhere to land but the environment.** No config model has a
  credential field, so putting a key in yaml is not merely discouraged.
- **The broker surface is a `Protocol`, not an ABC.** Adapters and test doubles
  satisfy it structurally without importing engine base classes.

### `src/` must never import `research/`

Research code is exploratory, unreviewed, and frequently look-ahead biased. If
production code can import it, a notebook helper written to peek at tomorrow's
close can end up inside a live sizing decision.

The rule is enforced twice:

1. **Statically** by ruff's `flake8-tidy-imports` banned-api rule (`TID251`),
   which fails the lint and the pre-commit hook.
2. **Dynamically** by `tests/leakage/test_no_research_imports.py`, which walks
   the AST of every module under `src/`. A lint rule can be silenced with a
   `noqa`; the test cannot. It also asserts that no module under `src/`
   manipulates `sys.path`, which would route around the rule entirely.

Traffic in the other direction is fine and expected: `research/` imports from
`src/`. `research/` is deliberately not a package (no `__init__.py`), so it is
not importable from `src/` even by accident.

---

## Setup

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
cd quant-engine
make install          # creates .venv and installs all dependency groups
```

### Credentials

Every secret is read from the environment, optionally populated from a `.env`
file. Nothing else reads them, and nothing writes them anywhere.

```bash
cp .env.example .env
$EDITOR .env          # fill in the values
```

| Variable | Used by | Required in |
| --- | --- | --- |
| `ALPACA_API_KEY_ID` | Broker | `paper`, `competition`, `live_real` |
| `ALPACA_SECRET_KEY` | Broker | `paper`, `competition`, `live_real` |
| `ALPACA_BASE_URL` | Broker | `paper`, `competition`, `live_real` |
| `THETADATA_KEY` | Options history | all modes |
| `FMP_API_KEY` | Events, fundamentals | all modes |

Paper and live use the same code path; only `ALPACA_BASE_URL` differs
(`https://paper-api.alpaca.markets` vs `https://api.alpaca.markets`).
`backtest` needs no broker credentials because it never reaches a broker.

`.env` is gitignored. Credentials are held as `SecretStr`, so `repr`,
`str`, and `model_dump()` all mask them; `Secrets.reveal(name)` is the single
sanctioned way to read one, and its result must never be logged.

Startup validation fails fast and names the missing variables — never values:

```python
from src.config import get_settings, validate_startup

settings = get_settings("live_real")
validate_startup(settings)   # raises MissingSecretsError listing NAMES only
```

### Git hooks

```bash
make hooks
```

Installs `ruff`, `ruff-format`, `mypy --strict`, and the project's own
credential scanner as pre-commit hooks. See [Secret scanning](#secret-scanning).

---

## Configuration

Load order, lowest precedence first:

```
config/base.yaml  ->  config/modes/{mode}.yaml  ->  environment  ->  CLI
```

```python
from src.config import get_settings, load_config, parse_cli_overrides

settings = get_settings()                      # cached singleton
settings = get_settings("competition")         # cached per mode
config = load_config("live_real", cli_overrides=parse_cli_overrides(["mode.kelly_fraction=0.2"]))
```

**Selecting a mode:** explicit argument, then `QUANT_ENGINE_MODE`, then
`default_mode` in `base.yaml` (currently `backtest`).

**Overriding a value from the environment:** `QUANT_` prefix, `__` for nesting.

```bash
QUANT_LOGGING__LEVEL=DEBUG QUANT_MODE__KELLY_FRACTION=0.5 python -m ...
```

Unrecognised `QUANT_*` variables are a startup error rather than a silent
no-op — a typo in an override is exactly the kind of thing that should not
fail quietly.

### Modes

| | `backtest` | `paper` | `competition` | `live_real` |
| --- | --- | --- | --- | --- |
| `kelly_fraction` | 0.3 | 0.3 | **1.0** | 0.3 |
| `max_position_pct` | 0.08 | 0.08 | **0.25** | 0.08 |
| `max_gross_exposure` | 1.0 | 1.0 | **2.0** | 1.0 |
| `max_cluster_exposure_pct` | 0.25 | 0.25 | **0.30** | 0.25 |
| `drawdown_halt_pct` | 0.15 | 0.15 | **none** | 0.15 |
| `rank_adaptive_sizing` | false | false | **true** | false |
| `max_spread_pct` | 0.03 | 0.03 | **0.05** | 0.03 |
| `target_delta` | 0.45 | 0.45 | 0.45 | 0.45 |
| `dte_multiplier` | 4.5 | 4.5 | 4.5 | 4.5 |
| `min_dte_exit` | 7 | 7 | 7 | 7 |
| `ladder_strikes` | false | false | false | false |

The bottom four rows are identical across every mode by design: strike and
expiry targeting is *strategy*, and a mode may not change it.

Nonsense is rejected at load time: non-positive fractions, `target_delta`
outside the open interval (0, 1), `min_dte_exit < 0`, a position cap exceeding
either the gross exposure cap or the cluster cap that contains it.

---

## Logging

JSON to a rotating file in `artifacts/logs/`, human-readable to the console.

```python
from src.config import get_settings
from src.monitoring.logging import configure_logging, correlation_scope, get_logger

settings = get_settings()
configure_logging(settings.config.logging, log_file=settings.config.log_file_path)

log = get_logger(__name__)
with correlation_scope() as correlation_id:
    log.info("signal_generated", symbol="AAPL", score=0.71)
    log.info("position_sized", contracts=3)
    log.info("order_submitted", occ_symbol="AAPL  240119C00150000")
```

All three records carry the same `correlation_id`, so one `jq` over the JSONL
log reconstructs a single signal's whole life through sizing, submission, and
fill. The id rides on a context variable, so no function has to thread it
through its signature.

A redaction processor strips credential-shaped keys and values from every
record before it reaches any sink, recursing into nested dicts and lists. Logs
get shipped and pasted into tickets; redaction belongs in one place rather than
at every call site.

---

## Secret scanning

`scripts/scan_secrets.py` runs as a pre-commit hook and blocks any commit
containing a credential-shaped string:

- `PK[A-Z0-9]{18,}` — Alpaca key ids
- `AK[A-Z0-9]{18,}` — Alpaca live / AWS-style access key ids
- `td1_prod_[a-f0-9]{32}` — ThetaData tokens
- `-----BEGIN ... PRIVATE KEY-----` — PEM blocks
- a 32+ character hex or base64 blob assigned to a name containing
  `key`/`secret`/`token`/`password`/`credential`/`authorization`

Findings are reported as `path:line: [pattern] ***REDACTED*** (N chars)`. The
scanner never prints the value it matched — a scanner that echoes secrets into
terminal scrollback and CI logs has only moved the leak.

The patterns live in `src/monitoring/patterns.py` and are shared with the log
redactor, so the two can never drift apart. That module is standard-library
only, because the hook runs under the system interpreter where the project
virtualenv may not exist.

For a genuine false positive, append `# pragma: allowlist secret` to that line.

---

## Development

```bash
make            # list targets
make all        # lint + typecheck + test
make lint       # ruff check + ruff format --check
make format     # apply fixes
make typecheck  # mypy --strict src
make test       # pytest with coverage
make clean      # remove caches and generated artifacts
```

### Tests

```
tests/unit/          module-level behaviour
tests/integration/   the scaffold itself: tree, packaging, secret hygiene
tests/leakage/       layering and look-ahead invariants
```

```bash
uv run pytest                                  # everything, with coverage
uv run pytest tests/unit -q --no-cov           # fast loop
uv run pytest -m leakage                       # invariants only
uv run pytest tests/unit/test_occ_symbol.py    # one module
```

Shared fixtures are in `tests/conftest.py`, including a frozen tz-aware
timestamp (`2024-03-15 14:30 UTC`) so no test depends on the wall clock.

---

## Assumptions and deviations

Decisions made where the brief was silent or where a stricter choice seemed
right. Anything here is cheap to reverse.

### Tooling

1. **`uv` was used.** It was already installed, so the poetry and pip fallbacks
   were not needed. The virtualenv pins **Python 3.12** (`requires-python` is
   `>=3.11`) because 3.12 has the widest wheel coverage for lightgbm and scipy.
2. **`lightgbm` needs a system OpenMP runtime.** It installs fine but cannot be
   imported on this machine until `brew install libomp`. Nothing under `src/`
   imports it yet, so no test is affected.
3. **The git root is this directory's parent**, so the project sits in a
   `quant-engine/` subdirectory of the repository. Hooks are installed with
   `pre-commit install --config quant-engine/.pre-commit-config.yaml`, which
   `scripts/install_hooks.sh` computes automatically. Every local hook entry
   works whether the git root is this directory or its parent, so re-rooting
   the repository needs no edits.
4. **`artifacts/.gitkeep` exists on disk but is untracked**, because the brief
   requires `.gitignore` to contain `artifacts/` and git cannot un-ignore a
   file inside an ignored directory.

### Layout

5. **`src` is itself a package.** Imports read `from src.execution.base import
   ...`. `pyproject.toml` sets `[tool.uv] package = false` and pytest adds the
   project root to `pythonpath`, so nothing needs installing to be importable.
6. **`src/config.py` is a module, not a package.** The brief's tree fixes the
   `src/` subpackages and configuration is not among them, so it lives as a
   top-level module rather than inventing a directory.

### Domain types

7. **`occ_symbol` is a derived `computed_field`, not a settable field.** It is a
   pure function of the other fields, so the two can never disagree. Parse an
   existing symbol with `OptionContract.from_occ_symbol(...)`.
8. **Greeks are `float`, not `Decimal`.** They are model estimates, not ledger
   amounts. Nothing settles against a vega.
9. **Money fields reject `float` outright** rather than coercing. Broker
   adapters should hand over `str` or `Decimal`.
10. **Timezone-aware non-UTC datetimes are accepted and normalised**; only naive
    datetimes are rejected. Rejecting an unambiguous `America/New_York`
    timestamp would be pedantry.
11. **`Quote` requires `ask > 0`** so `spread_pct` is always defined. `bid = 0`
    is allowed, since deep out-of-the-money options genuinely trade with no bid.
12. **Additions beyond the listed fields:** an `OrderStatus` enum (the brief
    gave `OrderResult.status` no type); an `OptionsTradingLevel` `IntEnum`
    (Alpaca levels 0-3); `OrderIntent.stop_price` (a `STOP` order is
    unrepresentable without it); and an optional `OrderResult.correlation_id`
    so a fill can be joined back to its intent outside the log stream.
13. **`Position` derives `asset_class`** from which instrument reference is set,
    rather than storing it, so the two cannot contradict each other.
    `OrderIntent` keeps the explicit field the brief specified, and validates it
    against the instrument.

### Configuration

14. **`ModeConfig` also rejects `max_position_pct > max_cluster_exposure_pct`.**
    A single position cannot be allowed more than the correlated bloc that
    contains it. Both shipped mode files satisfy this comfortably.
15. **`backtest` and `paper` mirror `live_real`'s risk numbers.** The brief gave
    values only for `competition` and `live_real`. Backtests should measure what
    the conservative deployment would actually have done, and paper is a
    rehearsal for live.
16. **Mode selection uses `QUANT_ENGINE_MODE`**, kept distinct from the
    `QUANT_MODE__*` override namespace to avoid ambiguity.
17. **`default_mode` in `base.yaml` is consumed by the loader** and is not a
    field on `AppConfig`; the resolved mode is `config.mode.mode_name`.
18. **Required secrets differ by mode.** `backtest` requires only
    `THETADATA_KEY` and `FMP_API_KEY`, since it never reaches a broker.
19. **No paper/live URL cross-check is enforced.** Refusing to run `live_real`
    against a paper URL would be a useful guard but is a policy decision, and
    policy is business logic.

---

## Phase map

| Phase | Scope | Status |
| --- | --- | --- |
| 1 | Scaffold, domain types, config, logging | **this session** |
| 2 | Data ingestion: ThetaData, FMP, Alpaca | not started |
| 3 | Universe, features, labeling | not started |
| 4 | Models and regime detection | not started |
| 5 | Backtest engine and `BacktestBroker` | not started |
| 6 | Portfolio construction and risk | not started |
| 7 | Live execution and `AlpacaBroker` | not started |
| 8 | Validation and monitoring | not started |

Architecture decisions are recorded in [`docs/adr/`](docs/adr/README.md).
