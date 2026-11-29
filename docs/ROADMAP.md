# Roadmap

Product roadmap derived from [REPOSITORY_AUDIT.md](REPOSITORY_AUDIT.md). The GSD execution
roadmap with phase plans is `.planning/ROADMAP.md`; items here become GSD phases when
scheduled. Complexity: S (under a day), M (1-3 days), L (a week or more). "Approval" means
the change touches safety posture, money math, or credentials and needs the owner's explicit
yes before implementation.

## P0: security, correctness, stability

| ID | Item | Files | Size | Depends on | Approval | Acceptance |
|----|------|-------|------|------------|----------|------------|
| P0-1 | **Done, 2026-11-26.** Remove `PUMPGROK_OD04_PROBE_REVIEW: "approved"` from compose; document setting it in the secret env file after review | `docker-compose.yml`, `docs/OPERATIONS.md` | S | none | Yes | compose default service refuses live-paper until the operator sets the flag |
| P0-2 | **Done, 2026-11-28** (compose option 2026-11-26; live-paper loop P0-2b 2026-11-28; feed events are not yet traded). Make the default compose service long-running: either point it at `--serve --replay` or give `--live-paper` a loop that binds the health port | `docker-compose.yml` or `cli/verbs_state.py`, `supervisor/live_paper.py` | S (compose) / M (loop) | P0-1 | Yes | healthcheck passes; no restart loop |
| P0-3 | **Partly done, 2026-11-28.** WIP committed by the owner (`f0abf80`); `CurveRiseTracker` and the momentum gate implemented. Open: 27 ruff findings in the four owner scripts. Commit or drop the untracked WIP: fix ruff findings in four scripts; implement `CurveRiseTracker` or remove `tests/engine/test_momentum_gate.py` | `scripts/*.py`, `src/pumpgrok/engine/pipeline.py` | S-M | owner's intent | No | `make check` green on a clean clone |
| P0-4 | **Done, 2026-11-26.** Decide large fixtures (`live-06/07/08`, 1.1 GB total): git-ignore, move under `var/recordings/`, or LFS | `.gitignore` | S | none | Owner choice | no fixture over 10 MB tracked without LFS |
| P0-5 | **Done, 2026-11-26.** Remove duplicated stale lines from `README.md`, `ARCHITECTURE.md`, `CLAUDE.md` | those files | S | none | No | each statement appears once and matches code |
| P0-6 | **Done, 2026-11-26.** `.env` permission check in `pumpgrok doctor` (warn on group/world bits) | `src/pumpgrok/doctor.py` | S | none | No | doctor prints a warning for mode 664; test covers it |

## P1: data quality, reliability, paper realism

| ID | Item | Files | Size | Depends on |
|----|------|-------|------|------------|
| P1-1 | **Layout read off mainnet, 2026-11-29 (D-020).** `scripts/probe_pump_accounts.py` (the probe; there is no `probe_curve_layout.py`) now decodes live 166-byte curves as `decoded_pending_review`: the real layout is the 49-byte prefix, then the creator pubkey and an 85-byte trailer, not a mint pubkey after the discriminator. Trade-event decode is consistent: low `S` ticks are Mayhem-mode curves, not decode errors. Open: a human promotes ASSUMED to VERIFIED (OD-04); the filter reads `S` as real SOL in the curve while recordings carry virtual reserves (D-020) | `tools/onchain/curve_layout.py` | S (needs RPC access: approval for credentials if a paid RPC is used) | none |
| P1-2 | **Done (tool meta), 2026-11-26.** `ToolMeta` carries `observed_at`, `subject`, `quality` next to `source` / `fetched_at` / `stale`; every production `ToolSpec` declares `quality` (test enforced) and the `tool()` wrapper stamps it. Availability is `stale` or a `DataStale` / `DataBlind` raise. Not done: `confidence` (belongs to P2-1 analysis outputs, D-011) and on-chain observed time on datafeed ticks (P1-2b: needs slot / blockTime from the feed; changes event-mode golden hashes) | `core/tool.py`, `tools/**` specs | M | none |
| P1-3 | **Done, 2026-11-29.** Deterministic research-verdict mapping (REJECT / WATCH / RESEARCH / APPROVED_FOR_PAPER_SIMULATION); agents can only lower it. `risk/verdict.py`; surfaced by `risk.check_limits`, which now feeds every stored signal on the mint into the verdict (`lowered_by_agents` in the output; D-018) | `risk/verdict.py`, `tools/risk/check_limits.py` | M | P2-3 for agent input |
| P1-4 | **Done, 2026-11-26.** `assumptions_json` (fee model and params, latency distribution, drop probability, partial-fill cap, price basis, curve-layout status) on every `FillRecorded` and CONFIRMING `OrderRejected` row. `dataset_id` (P1-4b, done 2026-11-26): `dataset_digest` of the replay dataset on the same rows. `signal_id` (done 2026-11-26, D-013): the replay buy cites the stored engine signal; the adapter refuses an unknown id. `decision_id` and `correlation_id` link fill to decision and cycle | `execution/assumptions.py`, `execution/paper_adapter/*.py`, `ledger/events.py`, `contracts/events/*.schema.json` | M | none |
| P1-5 | **Done (wiring), 2026-11-26.** `events/feed_link.py`: `FeedLink` reports each frame to `SourceSupervisor` and risk `FeedHealth`; `run_feed` reconnects with backoff and resync on the injected clock; `build_event_desk` builds the `pumpportal` link; `EventDesk.source_states()` feeds `doctor_source_lines`. Open: a process that starts the event desk and a socket transport (P0-2b), and passing live desk states to `doctor` | `supervisor/event_desk.py` | M | none |
| P1-6 | **Measured, constants unchanged, 2026-11-29.** [CALIBRATION.md](CALIBRATION.md) (generated by `execution/calibration.py`, test enforced) records the six live dataset digests. Passive log recordings carry no fee, trade size, signature or submission, so fees, latency, drop and partial fills are not observable; every constant stays REVIEW. Measured instead: curve move at the latency model's 0.4 / 1.2 / 2.73 s horizons, and many ticks with `S` below 30 SOL, which D-020 traced to Mayhem-mode curves (not a decode misread). Open: real confirmed transactions to calibrate against | `execution/fees.py`, `execution/latency.py`, `scripts/measure_replay.py` | M | recorded data (in progress) |
| P1-7 | **Done, 2026-11-28.** Ledger backup is an online SQLite snapshot (was a raw file copy of a WAL database), verified, timestamped, with `--keep` retention; host cron line in OPERATIONS section 4. No compose sidecar (an operator cron is simpler and keeps the container read-only) | `docs/OPERATIONS.md`, compose | S | P0-2 |

## P2: agents, wallet intelligence, strategy research

| ID | Item | Files | Size | Depends on |
|----|------|-------|------|------------|
| P2-1 | **Done (offline analysis), 2026-11-29.** `src/pumpgrok/wallets/intel.py`: `analyze_wallet(WalletHistory, clock=)` replays already-fetched swaps with FIFO lots per mint (integer lamports): realized PnL, closed / open positions, win rate, median hold time, unmatched sell units, completeness, a heuristic score and `confidence` (completeness times sample size; the P1-2 confidence field, D-011). Fewer than 5 closed positions is `insufficient_history` with no score. Input is validated as untrusted (D-017). Open: an RPC fetch adapter (decoding swaps from `getSignaturesForAddress` + `getTransaction`) and a WHALE read tool | `src/pumpgrok/wallets/`, `tests/wallets/` | L | P1-2 |
| P2-2 | Untrusted-content hardening for engine prompts: system-prompt clause, length caps on token text | `engine/agents/*.py` | S | none (changes request hash: re-record smoke LLM fixtures) |
| P2-3 | **Partly done, 2026-11-26.** `AgentReport` envelope (`engine/report.py`, [AGENT_CATALOG.md](AGENT_CATALOG.md) section 4) stored as `signal` journal notes via `record_signal`; the replay sniper records the engine BUY verdict. Done 2026-11-29 (D-018): stored recommendations feed `risk/verdict.py` through `risk.check_limits` (lower only; a malformed stored signal is refused), and a conflicting new signal writes one `disagreement` note. Open: seat and engine-LLM agents emitting reports | `engine/models.py`, `tools/journal/append.py` | M | none |
| P2-4 | **Done, 2026-11-29.** `summarize_v2` adds expectancy, average win and loss, median step return and Sortino; `bootstrap_mean_ci` gives a seeded percentile interval. Sensitivity report done 2026-11-29: `pumpgrok backtest --fixture <dataset> --sensitivity <folds>` (`backtest/sensitivity.py`) runs the desk defaults plus every declared candidate on the walk-forward folds, never the holdout, and prints min / median / max / spread / positive folds per set plus the parameter spread. The backtest report has a `## Strategy lab` section (gross win/loss ratio, mean step with a seeded 95% bootstrap interval, average win and loss, median step return, Sortino) over the holdout fills; existing report lines unchanged | `backtest/metrics_v2.py`, `backtest/report.py` | M | none |
| P2-5 | **Done, 2026-11-29 (D-019).** `grok.provider` (`grok` default, `openai_compatible`, `ollama`, `anthropic`) selects the wire shape in `core/llm.py` (`provider_for`); retries, budget, limiter and pessimistic fallback stay in `GrokAgent`; Grok requests byte-identical. `grok.agent_models` sets a model per agent. `GrokOps.snapshot()` adds `tokens_by_agent` and `latency_s_total`. Not done: the event-mode `GrokGateway` still has only its replay transport (no live provider behind it) | `core/llm.py`, `engine/agents/base.py`, `config/sections/core.py` | M-L | none |
| P2-6 | **Done (role), 2026-11-29.** STRATEGY_RESEARCHER is a read-only role hosted by `bot-09-journal`, not an eleventh seat (D-016): `research_manifest` narrows the journal manifest to eight declared read tools (ledger, PnL, exposure, positions, brief, docs, memory recall, ownership) and fails closed otherwise; the registry refuses every write, exec and alert tool for it (test enforced). Backtest and sensitivity results stay offline via `pumpgrok backtest`. Open: a registry read tool for backtest runs (moves the 37-tool catalog pins and the journal roster contract) and a caller that runs the role | `core/manifests.py` | M | P2-4 |

## P3: dashboard, notifications, UX

| ID | Item | Size | Depends on |
|----|------|------|------------|
| P3-1 | **Done, 2026-11-29.** `services/desk-gateway/src/desk_gateway/dashboard.py`: `GET /dashboard/<screen>` (overview, candidates, positions, journal, health, lab) behind the existing per-seat bearer tokens (any seat token views; 401 otherwise). Server-rendered ASCII HTML from the console primitives, ledger opened with a read-only sqlite URI, `default-src 'none'` CSP, no script or external asset, every column labeled SIMULATED, every page stamped with render time and last-event age; ledger text escaped, cut to 160 characters and scrubbed of the console's forbidden words. Not done: a browser login (the bearer header needs curl or a header-adding proxy) | L | P1-2, P1-4 |
| P3-2 | **Done, 2026-11-29.** Every alert is prefixed `[PAPER]`; `notify.muted_kinds` and per-kind `notify.cooldown_s` gate the network sinks only (stdout and the alert file always record); `critical` ignores both; unknown kinds refused at build. Daily and weekly summary: `report --daily --notify` from the operator's cron (no in-process scheduler) | M | none |
| P3-3 | **Partly done, 2026-11-29.** Strategy-lab screen: `/dashboard/lab` lists recorded `pumpgrok backtest` runs under `var/backtest/` (run id, dataset, seed, trial count, holdout net lamports, param-set hash). Open: wallet screen (needs P2-1); sensitivity reports are stdout-only, so they are not listed | M | P2-1, P2-4 |

## P4: optional integrations

| ID | Item | Notes |
|----|------|-------|
| P4-1 | DexScreener / GeckoTerminal adapters for post-graduation tokens | only after P1-2; free tiers have tight rate limits |
| P4-2 | RugCheck adapter as a second opinion, never a sole gate | external verdict is evidence |
| P4-3 | Social sources | only with lawful API access |
| P4-4 | `services/desk-signer` boundary for any future execution | separate process, separate review; live stays refused until then |

## Dependency graph

```mermaid
flowchart LR
  P01[P0-1 OD04] --> P02[P0-2 compose loop] --> P17[P1-7 backups]
  P12[P1-2 provenance] --> P21[P2-1 wallets] --> P33[P3-3 screens]
  P12 --> P31[P3-1 dashboard]
  P14[P1-4 attribution] --> P31
  P23[P2-3 AgentReport] --> P13[P1-3 verdicts]
  P24[P2-4 lab metrics] --> P26[P2-6 researcher seat]
  P24 --> P33
  P12 --> P41[P4-1 DEX adapters]
```

## Implemented in this increment

Increment 7 (branch `bot-00-chief/p1-5-event-sources`, after owner commit `f0abf80`):

- P0-2b: `run --live-paper --serve` loop (`supervisor/live_paper_loop.py`, PumpPortal
  transport `datafeed/portal_ws.py`), compose service runs it; fixed two blockers that kept
  `run --live-paper` from ever starting (OD-04 flag refused as an unknown setting; no
  `breakout_bps` for the default strategy).
- P0-3: `CurveRiseTracker` and the momentum gate (off by default; wired into replay candidate
  evaluation; `filter_settings_hash` leaves unset optional gates out, so no hash moved).

Increment 6 (branch `bot-00-chief/p1-5-event-sources`):

- P1-5 wiring: `events/feed_link.py`, event desk `pumpportal` link. No replay or pin
  change (the event desk is not on the replay path).

Increment 5 (branch `bot-00-chief/p2-3-signal-reports`):

- P2-3 `AgentReport` and persisted signals; P1-4b `signal_id` on orders and fills. P1-4 is
  complete. Trading-smoke gains two signal rows (seq 11 to 13); drift proven to be those
  rows plus the new field only.

Increment 4 (branch `bot-00-chief/p1-4b-signal-dataset`):

- P1-4b `dataset_id` on fills and CONFIRMING rejections (replay only); pins re-pinned with
  drift proven to be the new field only. `signal_id` open (D-012).

Increment 3 (branch `bot-00-chief/p1-2-provenance`):

- P1-2 done for tool meta: provenance fields on `ToolMeta`, `quality` on all 37 production
  tool specs, stamping in `core/tool.py`; datafeed observed time deferred as P1-2b.

Increment 2 (branch `bot-00-chief/p1-attribution-verdicts`):

- P1-3 done (risk-only): `src/pumpgrok/risk/verdict.py`, wired into `risk.check_limits`.
- P1-4 partly done: execution assumptions on fills and CONFIRMING rejections; trading-smoke
  pin re-pinned (CHANGELOG before/after lines; drift proven to be the new field only).

Increment 1:

- P0-1, P0-2 done (compose option): default `pumpgrok` serves the replay loop; live-paper
  root is opt-in profile `live-paper`, no restart, OD-04 flag from the operator shell. A
  long-running live-paper loop remains open (P0-2b, M, needs approval).
- P0-4 done: `live-06/07/08` git-ignored.
- P0-6 done: `pumpgrok doctor` secret-file permission warning.
- P0-7 done: Docker secret `/run/secrets/pumpgrok_env` is now loaded into the process env
  by both entry points (SECURITY_AUDIT S-03).

- Nine docs in `docs/` from the audit (this file and its siblings).
- P0-5 done: stale duplicate lines removed from `README.md`, `ARCHITECTURE.md` (root), and
  `CLAUDE.md`; `CLAUDE.md` now states that `run --record` and `run --live-paper` exist. No
  runtime change. `scripts/check.sh` and the 12 doc-referencing test modules pass.
