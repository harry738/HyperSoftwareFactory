# Subscription quota gate and failure class — design

**Status:** approved by the operator, 2026-12-03. Built in the RM-101 PR; the manual header check (below) is not done yet.
**Build plan:** R1.4 (limits and cancellation) and R1.7 (run reports). The idea of reading the subscription's usage windows comes from a review of an open-source agent control plane; the passive approach below is HSF's own.
**Scope:** the factory stops starting stages when the Claude subscription's 5-hour or 7-day window is nearly used, and waits for the reset. Each stage's usage row records why the stage ended. Nothing else changes.

## Why

The factory runs on a Claude subscription. Its dollar budgets are estimates that work as a brake. The real limit is the subscription's usage windows, and today the factory only finds a window is full when a stage fails part way through. That stops a job that did nothing wrong, and it uses up quota the operator wanted for their own sessions.

The proxy already sees every model response. Anthropic's responses to subscription clients carry rate-limit headers that report each window's use and reset time. Reading them where they already pass costs no extra call, needs no undocumented endpoint, and uses the token only where it already lives.

## Data flow

1. **The proxy records.** In `deploy/proxy.py`, `forward_response` reads the upstream response's headers whose names start with Anthropic's rate-limit prefix (`anthropic-ratelimit-`). It reads only those headers. It never reads the body or any `Authorization` value. After each response that carries them, it writes `quota.json` atomically: a temporary file in the same directory, then a rename.
2. **The file.** `quota.json` holds, for each window it saw (`5h`, `7d`), `utilization` (0 to 1), `status` and `reset_at` (UTC), plus `observed_at`. It holds no token, no request content and no project name.
3. **Who sees it.** A new named volume, `quota`, is mounted read-write into `egress-model` and read-only into `control`. The launcher neither mounts it itself nor passes it to any job container.
4. **The gate.** In `factory/bin/run`, `over_quota()` runs beside `over_budget()` before every stage. If either window's utilization is at or above its threshold and its `reset_at` is still in the future, it raises `Halt` and names the window and the reset time. That is the same path the daily budget uses: the run ends and every job stays where it is.
5. **The reset.** The loop starts a run every ten minutes. Once `reset_at` has passed, the old reading no longer applies and work carries on. Nothing waits on the operator.

### Thresholds

Two central settings in `$FACTORY_HOME/config.json`: `quota_5h_pct` and `quota_7d_pct`, both 95 by default. A project's `config.json` may set a lower value and never a higher one. A higher project value is refused and the setting is named, as the container limits already do. Only the operator edits the central values.

## Failure class

Each row that `run` appends to `usage.jsonl` gets a `class` field. It is derived from what `run` already knows. It labels the outcome and decides nothing new except the `quota` case below.

| `class` | When |
|---|---|
| `ok` | The stage ended normally. |
| `quota` | The CLI's result or output tail shows HTTP 429 with a subscription-limit status. |
| `transient` | The existing `TRANSIENT` pattern matches, and it is not `quota`. |
| `timeout` | `how == "timeout"`. |
| `stall` | `how == "stall"`. |
| `limit` | The CLI's own turn or cost cap (`max_` in `subtype`). |
| `config` | The CLI is missing, or the model login is refused (401 or 403). |
| `failed` | Anything else. |

Rows written before this change have no `class`. Readers treat a missing class as unknown.

### A window that fills during a stage

A stage can start at 94% and cross the limit part way through. That stage gets class `quota`. It is not a failed stage: the job stays in its stage, its round is not used up, and the stage's estimated cost is recorded as it is today. `run` then halts as in step 4. The next run after the reset resumes the stage from its saved Claude session (agent stages keep a writable session folder for this already). Today the same case stops the job.

## Edge cases

| Case | Behaviour |
|---|---|
| No `quota.json` yet (a fresh proxy) | The gate allows the stage and logs `quota: unknown` once per run. The first model call fills the file in. Blocking on unknown would stop the factory from ever starting. |
| Local mode (no proxy) | The same as above. Local mode is a test harness. |
| A stage made model calls but no reading arrived | The run log and the dashboard say "quota gate blind". This is a warning, not a stop, so a change to Anthropic's headers cannot halt the factory. |
| `quota.json` cannot be parsed | Treated as no reading. The atomic rename should prevent it. |
| The clock on `control` is wrong | `reset_at` is compared with `control`'s UTC clock. Docker Desktop keeps container clocks in step with the host; no extra handling. |

## Dashboard

One line per window: utilization as a percentage, and the reset time. When the gate is blind, the warning replaces the line.

## Security

- The token stays in `egress-model`. The new code reads response headers, never request headers.
- `quota.json` reaches only `control`, which already holds more sensitive state. No job container can read it or write it, so a compromised stage cannot fake a low reading to keep itself running.
- The proxy's allowlist and paths do not change.

## Testing

- **Proxy.** A fake upstream returns the rate-limit headers. The test asserts that `quota.json` is written with the expected fields and values, that a response without them leaves the last reading in place, and that no request header value appears in the file.
- **`test_run.py`.**
  - A 96% reading halts before the stage.
  - A 96% reading whose `reset_at` has passed is allowed.
  - No file allows the stage and logs "unknown" once.
  - A project threshold above the central one is refused.
  - A stand-in CLI that ends with a 429 subscription-limit error leaves the job in its stage with class `quota` and its round unchanged.
  - Each `class` value comes from its row in the table above.
- **Manual, once.** On the first signed-in run in docker mode, log the names of the rate-limit headers (names only, no values) to confirm the prefix and the window names. If they differ, slice 2 is corrected before slice 3 merges.

## Slices

One issue and one PR each, chained with `blocked_by`, all `human-merge`.

1. **Failure class.** Add `class` to usage rows and hold the job in its stage on `quota`. Run side only; no proxy change.
2. **The proxy records.** `quota.json` written by `egress-model`, and the `quota` volume in `deploy/compose.yaml`. Includes the proxy tests.
3. **The gate.** `over_quota()`, the two central thresholds (tighten-only), and the dashboard line.

## Not in scope

- An active call to an account usage endpoint. It is undocumented, and it is reported to refuse `setup-token` credentials.
- Notifying the operator when the gate holds. That arrives with R1.7's `notify` action.
- Choosing which job runs first when quota is short. One job runs at a time until R3.
