# Decisions

Architecture decision log for the 2026-11-26 audit and the work it schedules. Earlier
decisions live in `.planning/` (CONTEXT files, `D-NN` ids) and in the design docs; this log
does not restate them. Format: context, decision, consequence.

## D-001 Evolve in place; no rewrite

Context: the brief asks for a production research desk. The audit found ~44k lines with
3,290 passing tests covering paper fills, risk, replay, backtest, and promotion.
Decision: keep every existing module and boundary. New work lands as additions next to the
modules it extends.
Consequence: roadmap items name existing files; no item replaces a working module.

## D-002 The deterministic risk engine stays the only approval authority

Context: the brief adds agent roles and research verdicts.
Decision: agents emit evidence and a recommendation limited to REJECT, WATCH, or RESEARCH.
Only the deterministic mapping from `RiskDecision` can yield
`APPROVED_FOR_PAPER_SIMULATION`, and agent input can only lower a verdict.
Consequence: no prompt change can raise the desk's risk appetite.

## D-003 No new seats in the first increment

Context: the brief lists QUANT, NARRATIVE, SKEPTIC, STRATEGY_RESEARCHER. Existing SIGNAL,
SHILL + `narrative`, and `checker` already cover the first three.
Decision: map the proposed roles onto existing seats and engine agents
([AGENT_CATALOG.md](AGENT_CATALOG.md) section 3). Add STRATEGY_RESEARCHER only after the lab
metrics it would read exist (ROADMAP P2-6).
Consequence: no change to `ownership.yaml` or rosters now. More agents are not assumed to
improve outcomes.

## D-004 SQLite stays

Context: the brief mentions time-series optimization and new entities.
Decision: keep the append-only SQLite ledger and the SQLite event store. Add indexes or
tables through `ledger/migrations/` only when a measured query needs them.
Consequence: no new database dependency; backup stays a file copy with chain verification.

## D-005 Security-posture changes wait for owner approval

Context: compose pre-approves `PUMPGROK_OD04_PROBE_REVIEW` and its default command does not
serve. Fixing either changes deployed behavior.
Decision: document both (SECURITY_AUDIT S-01, OPERATIONS section 2), schedule as P0-1 and
P0-2, and do not edit compose without explicit approval.
Consequence: the defect stays in the tree until approved; the workaround is documented.

## D-006 Do not touch the owner's uncommitted work

Context: four scripts, two tests, and twelve fixture directories are untracked; one test
fails collection.
Decision: leave them unmodified; report the lint and import failures; run the suite with
that test ignored and say so.
Consequence: `make check` on this working tree fails until the owner finishes or drops the
work (ROADMAP P0-3).

## D-007 New external data providers come after the provenance envelope

Context: DexScreener, GeckoTerminal, and RugCheck are absent.
Decision: add no provider before ROADMAP P1-2 defines how every datum records source,
times, quality, and availability.
Consequence: new providers arrive already attributed; missing data is reported as
`unavailable`, never filled.

## D-008 Default compose service serves the replay loop (amends HOST-16)

Context: HOST-16 put `run --live-paper` in the default `pumpgrok` service with
`PUMPGROK_OD04_PROBE_REVIEW: "approved"` committed. That command exits after building, so
the healthcheck never passed and `restart: unless-stopped` looped it; the committed flag
bypassed a human review.
Decision (owner approved 2026-11-26): the default service runs
`run --mode paper --serve --replay tests/fixtures/replay/smoke`. The live-paper root moves
to service `pumpgrok-live-paper` under profile `live-paper`, `restart: "no"`, no port, with
the OD-04 flag interpolated from the operator's shell and empty by default. The
`pumpgrok-replay` service is removed because the default now does the same job.
Consequence: `tests/hosted/test_compose_live_root.py` and
`tests/safety/test_compose_hardening.py` assert the new topology. A long-running live-paper
loop is a separate, code-level item (ROADMAP P0-2b).

## D-009 Research verdict categories and the check_limits cap

Context: P1-3 needs a deterministic mapping from risk reasons to research verdicts.
Decision: data uncertainty and desk capacity/state map to WATCH (the candidate is not
judged); governance and candidate-quality failures map to REJECT; unknown reasons REJECT.
A pass caps at RESEARCH unless every rule was evaluated, so the structural
`risk.check_limits` view can never read as approved.
Consequence: a test pins full coverage of `STEP_IDS`; adding a step forces a category choice.

## D-010 Execution assumptions travel on each row, not by reference

Context: P1-4 must make each simulated fill traceable to its model.
Decision: store the full canonical assumptions JSON (about 500 bytes) on each fill and
CONFIRMING rejection, instead of a reference to a separate config row. Pydantic dumps
defaults, so every new `FillRecorded`/`OrderRejected` payload gains the key; the
trading-smoke pin was re-pinned after proving the payloads differ by that key only.
Consequence: a row is self-describing even if config history is lost; ledger growth is
small at paper volumes.

## D-011 Provenance is declared per tool and stamped centrally

Context: P1-2 asked for source, observed and retrieved time, subject, quality, confidence
and availability on tool meta and datafeed ticks.
Decision: `quality` is a closed set declared on each `ToolSpec`, so a tool's data class sits
next to its backend and a coverage test fails on an unclassified tool. The `tool()` wrapper
stamps `quality`, `subject` (input `mint`, `creator`, `ticket_id`) and, for ledger reads,
`observed_at`; a tool can still set any of them itself. `observed_at` stays `None` when the
source does not report it rather than copying the fetch time. No `confidence` field on raw
data: nothing measures it, and a constant would be invented precision; it belongs to
analysis outputs (P2-1). No separate `availability` field: `stale` plus the
`DataStale` / `DataBlind` raise already express it. Datafeed ticks are unchanged (they carry
source, subject and receive time; adding fields moves event-mode golden hashes): P1-2b.
Consequence: every tool output now says what kind of data it is; `market.price`,
`market.liquidity` and `onchain.lp_status` are visibly `onchain_assumed` until the curve
layout probe (P1-1) confirms the layout.

## D-012 Dataset identity is the backtest dataset digest; signal identity waits for a signal record

Context: P1-4b asked for `dataset_id` and `signal_id` on each simulated fill.
Decision: `dataset_id` is `backtest/manifest.py` `dataset_digest(dataset_dir)`, passed to the
`PaperAdapter` by the replay runtime and stamped beside `assumptions_json`. It is the digest
backtest run ids already pin, so a replay fill joins to every backtest run over the same
bytes. Live-data paper has no sealed dataset and records an empty value; the row `source`
column already separates replay from paper. `signal_id` is not added yet: the ledger holds
no signal record (the engine's BUY verdict is an in-memory `CandidateVerdict`), so an id
would reference nothing. It needs a persisted signal first, either an `AgentReport` journal
note (P2-3) or a signal row, and then an optional `signal_id` on `PlaceIn` / `OrderRequest`.
Consequence: replay attribution is fill -> decision (`decision_id`) -> cycle
(`correlation_id`) -> model (`assumptions_json`) -> data (`dataset_id`).

## D-013 A signal is a stored AgentReport; orders cite it by its note key

Context: D-012 deferred `signal_id` because nothing persisted a signal. Option 1 (user
choice, 2026-11-26): build the P2-3 report envelope first, then cite it.
Decision: `AgentReport` (`engine/report.py`) is stored by `record_signal` as a `JournalNote`
with `note_kind = signal`; the note's content-derived idempotency key is the `signal_id`,
so the same report always gets the same id and `LedgerStore.by_key` resolves it.
`OrderRequest` and `exec.place` accept an optional `signal_id`; the paper adapter refuses an
id that does not resolve to a signal note (`signal_unknown` at ACCEPTED, before risk) and
stamps the id on the fill or rejection. The replay sniper writes the engine's BUY verdict
as a signal (agent `engine.pipeline`, version = `filter_settings_hash`, evidence = dataset
digest and tick time, recommendation `RESEARCH`) with a constant correlation id so the
replay id stream is unchanged. `Finding.confidence` is optional and stays null unless
measured. `order_hash_for` does not include `signal_id`: risk binds the order economics,
not its rationale.
Consequence: a replay fill traces to decision, cycle, model, data and the signal that
prompted it. Seat-written signals (via `journal.append`) and feeding report
recommendations into `risk/verdict.py` remain P2-3 follow-ups.

## D-014 One link object feeds both source health and risk feed health

Context: P1-5. `SourceSupervisor` (backoff, staleness, cursor) and the risk engine's
`FeedHealth` both tracked feed freshness but nothing connected them, and no loop used the
backoff.
Decision: `FeedLink` is the `supervisor` the existing datafeed adapters already accept, so
`PortalFeed` and `LogsFeed` need no change; every good frame updates both objects with the
same timestamp. `run_feed` owns reconnects: a clean stream end counts as a disconnect,
transport errors (`OSError`, `TimeoutError`, `ConnectionError`) reconnect after the
supervisor's backoff, anything else propagates rather than retrying forever. The loop takes
`connect` from the caller and opens nothing itself. The paper-mode policy is unchanged: a
stale required feed degrades, and only live mode fails closed (RSK-03).
Consequence: once a process runs the event desk with a transport (P0-2b), feed silence
reaches `RiskEngine.check` with no further wiring.

## D-015 The live-paper loop observes; it does not trade

Context: P0-2b. `run --live-paper` built its desk and exited, and in practice never started:
settings refused `PUMPGROK_OD04_PROBE_REVIEW` as an unknown `PUMPGROK_*` name, and the
default strategy was built without its required `breakout_bps`.
Decision: the OD-04 flag joins `NON_SETTING_ENV_NAMES`; the CLI passes `breakout_bps=100`
(the backtest default). `--serve` runs `serve_live_paper`: PumpPortal transport ->
`PortalFeed` -> `FeedLink` -> `run_feed`, plus `/healthz` and `/readyz`. Health is `ok` only
after a real frame (the source supervisor alone calls a never-framed source live). Feed
events are counted, not routed into strategies, and `place` stays `_no_place`: routing
feed events into strategies and intents is the next step and needs its own review. The
transport drops any message that is not a JSON object with a known `txType` and a mint, and
subscribes only through the read-only allowlist. Compose runs the loop under the opt-in
profile with a container-internal health port and no restart.
Consequence: the live-data path can now be exercised end to end without any order path.

## D-016 The strategy researcher is a read-only role, not an eleventh seat

Context: P2-6 asked for a STRATEGY_RESEARCHER seat with a read-only roster. The desk is
ten seats by construction: `SEAT_RE` and `BotManifest.id` allow only `bot-00` to `bot-09`,
the manifest loader refuses any seat outside `EXPECTED_SEAT_IDS`, and the supervisor,
event cycles, prompt assembly and gates all count ten.
Decision: the researcher is a role hosted by `bot-09-journal` (post-trade review already
lives there). `core/manifests.py` declares `STRATEGY_RESEARCHER_TOOLS`, eight read tools
(ledger, PnL, exposure, positions, brief, docs, memory recall, ownership), and
`research_manifest` narrows the journal manifest to exactly those grants. It fails closed
if any declared tool is not a `read` grant of the host. The registry then refuses every
write, exec and alert tool for the role. No roster contract, prompt or seat count changes.
Backtest and sensitivity results reach the role offline through `pumpgrok backtest` (and
`--sensitivity`). No registry tool reads them yet: adding one moves the 37-tool catalog
pins, the journal roster contract and the assembled prompts, so it is its own change.
Consequence: research access is test-enforced read-only. It runs as the journal seat
identity, so audits show `bot-09-journal`. No supervisor loop calls it yet.

## D-017 Wallet intelligence is pure analysis over fetched swaps

Context: P2-1. Wallet quality needs per-wallet history, but decoding swaps from RPC is
network-bound and not yet probed, and fetched history windows are partial.
Decision: `wallets/intel.py` takes a validated `WalletHistory` (base58 signature and mint
patterns, non-negative lamports, positive units, unique signatures) and does no I/O. PnL
is FIFO per mint in integer lamports; a sell beyond the buys seen in the window is counted
as unmatched and lowers completeness instead of being guessed. Trades stamped more than
60 s after the injected clock are refused. Below 5 closed positions the status is
`insufficient_history` and the score is None. `confidence` is completeness times
min(1, closed / 20); completeness is halved when the fetch was truncated. The score is a
heuristic over realized history (half win rate, half clamped return on closed cost).
Consequence: the analysis is testable offline and deterministic; the RPC adapter and a
WHALE read tool are separate follow-ups and need a live probe of the swap decoding.

## D-018 Stored signals lower the verdict; conflicts are recorded, not resolved

Context: P1-3 / P2-3. `research_verdict` accepted agent recommendations but nothing fed it
the stored signals, and two agents disagreeing left no trace.
Decision: `risk.check_limits` passes every stored signal on the mint
(`signal_recommendations`) to `research_verdict`, which keeps the lowest and can never raise
the deterministic verdict. A stored signal that does not parse as an `AgentReport` raises
`MalformedSignal`: skipping it could drop a REJECT. A new signal whose recommendation differs
from an earlier one on the same subject appends one `JournalNote` with the new
`note_kind = disagreement` (key derived from the new signal id), naming every side. The desk
does not resolve the conflict; the lowest recommendation already governs the verdict.
Consequence: agent input reaches the verdict read path only; `RiskEngine.check` and the paper
fill path are unchanged. Seat and LLM agents still do not emit reports.

## D-019 One agent class, a provider seam for the wire shape

Context: P2-5. `GrokAgent` posted the x.ai chat-completions body directly, so any other
model API needed a second agent stack.
Decision: `core/llm.py` gains `provider_for(name)`: `OpenAIChat` (Grok, OpenAI-compatible
servers, Ollama) and `AnthropicMessages`. A provider owns only the path under `base_url`,
the headers, the request body and the reply parse (usage normalized to `prompt_tokens` /
`completion_tokens`). Retries, budget, limiter, fallback and JSON-schema parsing stay in
`GrokAgent`. `grok.provider` defaults to `grok`; the Grok body, headers and URL are
byte-identical to before (test enforced). The key still comes from
`PUMPGROK_GROK__API_KEY` and travels only as a header (`Authorization: Bearer` or
Anthropic `x-api-key`). Plain `http` is accepted only for an Ollama `base_url` on a
loopback host, and a non-Grok provider must set its own `base_url`. `grok.agent_models`
overrides the model per agent (keys checked against the four model-calling agents).
`GrokOps` adds per-agent tokens and summed call latency on the injected clock.
Consequence: switching model vendor is configuration only. The event-mode `GrokGateway`
is unchanged; it still runs on its replay transport. Replay LLM records do not depend on
the agent request body, so no fixture moved.

## D-020 The curve layout comes from mainnet bytes; Mayhem curves are real, not decode errors

Context: P1-1 and P1-6. 22-41% of recorded live ticks carried virtual SOL below the 30 SOL
a standard curve opens with, and P1-6 assumed a mis-decoded event. The account probe also
refused every mainnet curve ("completion flag not boolean").
Decision: read-only RPC on 2026-11-29 (slot 475414656, public keyless endpoint) showed
(a) the 166-byte curve account is the 49-byte prefix (discriminator, five u64 counters,
completion flag), then the creator pubkey and an 85-byte trailer; the decoder had a mint
pubkey after the discriminator, shifting every field by 32 bytes. Fixed, with the mainnet
bytes as a test fixture. (b) The low-`S` trade events come from the pump program itself
with `mayhem_mode = true` and 0 bps fees; their virtual minus real token reserve is the
standard 279.9e12, and a Mayhem curve account read 0.025 SOL of virtual SOL. The decode is
consistent; these are Mayhem-mode curves and stay priced (constant product held to 0.1%
on a sampled buy). `S = 0` ticks have no price and now fail closed in `tick_to_candidate`.
The layout status stays ASSUMED until a human promotes it (OD-04).
Consequence: replay and backtest prices from live recordings are usable. Open: the filter
treats `S` as real SOL in the curve (completion at 85 SOL), but recordings carry virtual
reserves (a fresh standard curve reads 35% progress), and Mayhem curves read as fresh.
Correcting that moves the synthetic fixtures and their pins, so it is a separate change.

## D-021 The filter reads S as the virtual SOL reserve; Mayhem curves are refused

Context: D-020 left one gap. Recorded and streamed `S` (recorder `virtual_sol_reserves`,
PumpPortal `vSolInBondingCurve`) is the curve's virtual SOL reserve, but the filter read it
as real SOL in the curve (`S / 85 SOL`). A fresh standard curve, which opens at 30 SOL of
virtual reserve, read 35% complete, and Mayhem-mode curves (virtual SOL far below 30) read
as fresh and were admitted.
Decision: `engine/monitor.py` `curve_progress_from_virtual` computes progress as
`(S - 30 SOL) / 85 SOL`, used by `tick_to_candidate` and the PumpPortal create parser.
`passes_filter` refuses `0 < sol_in_curve < 30 SOL` as `nonstandard_curve`: the paper fill
and impact model was built for standard curves, and Mayhem liquidity is too thin for it.
`S = 0` still fails closed as unknown reserves. A PumpPortal create event without
`vSolInBondingCurve` keeps its old 0.0 progress (pinned characterization; a known fail-open).
The hand-authored `smoke` fixture moves to the virtual scale: each `S` gains 30 SOL and `T`
is scaled so every tick keeps its spot price, so its scenarios (buy mint B, take profit)
are unchanged. Test tick helpers follow the same rule.
Consequence: on live-04, BUY verdicts drop from 982 to 740 and live-01 from 253 to 23; most
earlier BUYs were Mayhem curves. Trading-smoke pins move (reserves, fill sizes and the smoke
dataset digest); row count and row types are unchanged.

## D-022 Live win rate comes from replaying whole recordings, not a real-time paper loop

Context: step 3 of the live-data plan asked for a paper win rate on live data. The
live-paper loop subscribes only to PumpPortal new-token and migration events: it has no
per-mint price stream, so a strategy behind it could neither price an entry nor exit one.
The backtest verb scores only the holdout slice, one or two trades on a 10-60 minute
recording.
Decision (owner choice, 2026-11-29): record with `scripts/record_pumpfun.py` (read-only
public RPC and PumpPortal), then `pumpgrok backtest --fixture <dir> --round-trips` replays
the whole recording once through the tested paper path (filter, risk, PaperAdapter, exit
rules) and scores each `PositionClosed` row as one round trip; open positions are counted
with their unrealized PnL at the last mark. It is not a promotion input. Two replay folds
(exit-rule `sync`, `PaperAdapter._fold_state`) now fold only appended ledger rows instead
of the whole ledger each call; the pins are unchanged.
Consequence: win rate on live data is measurable now. A real-time live-paper loop (price
stream, routing, marks) stays a separate build. With the desk defaults (3 open positions,
-30% / +120% / 1 h exits) a short recording closes few positions, so the sample grows with
recording length, not with candidate count.


## D-023 The risk path verifies only ledger rows appended since its last check

Context: every risk check and halt evaluation re-hashed the whole ledger with
`LedgerStore.verify()`, which made replay quadratic in ledger length. A one-hour live
recording took 1393 s to replay, and a four-hour one would take hours.
Decision (owner approval, 2026-11-30): `LedgerStore.verify_new()` re-hashes the last row this
handle verified (the anchor) and every row after it, then moves the anchor. The first call,
an INCONSISTENT handle, or a missing anchor row runs the full `verify()`. Only the two risk
steps (`evaluate_halts`, the `ledger_inconsistent` step) use it. Startup readiness,
recovery, `pumpgrok verify`, backup, reconcile, the risk tools and the paper close path keep
the full `verify()`.
Consequence: a new row that does not chain or hash is still refused on the next check, and
the SQLite triggers still refuse UPDATE and DELETE. An in-place edit of a row older than the
anchor, which needs the triggers dropped first, is not caught by the risk path. The next
full `verify()` catches it.
