# Ideas borrowed from KalFactory

**Status:** design note only. Nothing in this note is started. The operator reviews it before any slice.
**Build plan:** phases and rows are the ones in the [build plan](../build-plan.md) (five phases, [feature register](../build-plan.md#feature-register)). This note adds no row and no number.
**Licence:** KalFactory is MIT ([core](https://github.com/Kalmantic/KalFactory-core/blob/8c213146eaec455a1c1af3451bce51be526867a4/LICENSE), [plugins](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/LICENSE), [inspector](https://github.com/Kalmantic/KalFactory-inspector/blob/bbae0ed454f487d845c172963c77143cdc379a39/LICENSE)). Ideas only. No code, schema or prose is copied.

## Context

KalFactory is a young MIT local multi-agent coding workspace. The three public repos were created on 3 December 2026. Each has one public contributor, and none had a release or a tag when this note was checked. These are candidates only. HSF already has container isolation, cost accounting, a signed evidence bundle ([RM-091](../build-plan.md#feature-register), Phase 2), fail-closed merge and operator-only merge.

Sources were read on 11 December 2026. Links point at those commits. Each default branch was last pushed on 7 December 2026.

## Now

Each item below is a design note or a trial. None is started. Size is small: one check, one label, or one table.

### 1. Independence by underlying vendor

**Verdict:** adopt. **Extends:** [RM-089](../build-plan.md#feature-register) (Phase 2, proposed). **Size:** small.

An independence class is the underlying model vendor, not the provider or transport name. Two bindings share a class when they resolve to the same vendor. A transport or a router takes the class of the model owner, so a routed model cannot stand in as a separate checker. When a role reviews another role's output, team formation assigns a healthy binding of a different class if one exists. If independent review is required and no second class is healthy, formation records a gap instead of pairing them. When the plan's assurance is independent, policy refuses a review gate unless an author and a checker on that gate are in different classes.

Sources: [dynamic team](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/docs/dynamic-team.md), [binding class](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/src/harness/provider-binding-identity.shared.ts), [team formation](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/src/formation/form-team.shared.ts), [plan policy](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/src/policy/factory-policy.shared.ts).

RM-089 already requires `builder_lab != verifier_lab` and `builder_lab != holdout_lab` in script. HSF would also refuse a builder and its checker when they resolve to the same underlying vendor, including two lab names in front of one vendor, or a router in front of that vendor. No second vendor means stop for the operator. A same-vendor review does not count.

### 2. "Not collected" coverage labels

**Verdict:** adopt. **Extends:** [RM-107](../build-plan.md#feature-register) and [RM-075](../build-plan.md#feature-register) (both Phase 3). **Size:** small.

The impact view labels a source it does not measure "Not collected" (token ledger, merged-PR history, evals, organization identities). A metric whose coverage is unavailable is shown as "Unavailable", with no number, and a partial count as "At least N". Those gaps are not shown as 0. The inspector does the same for a missing run fact: one line, "not recorded for this run", and it does not estimate the gap.

Sources: [impact labels](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/src/factory-impact-presentation.shared.ts), [inspector gaps](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/docs/throughput.md).

RM-107's drawer and RM-075's cards already read job files. RM-075 shows no time-in-stage badge when the stage has no move row. HSF would use the words "not collected" for any dashboard or evidence figure the engine does not measure, and would never show that gap as 0.

### 3. Agent-readiness repo scan

**Verdict:** trial. **Extends:** [RM-028](../build-plan.md#feature-register) and [RM-001](../build-plan.md#feature-register) (both Phase 1). **Size:** small.

The inspector's repo lens asks whether an agent can work in the tree. From [repo readiness](https://github.com/Kalmantic/KalFactory-inspector/blob/bbae0ed454f487d845c172963c77143cdc379a39/packages/aidascore/src/rules/repo.ts):

| Inspector check | HSF today (RM-028 / RM-001) | Could add |
| --- | --- | --- |
| One command that returns non-zero, and test files | Tests present, and the checks script written | Say the command must return non-zero and finish quickly |
| Files too large to read whole | No row | A warning for oversized files |
| No agent context file | An agent context file is already required | Already covered |
| A huge tree, deep nesting, or a crowded directory | No row | A warning, not a gate |
| Generated or vendored paths in the tree | Dependency manifests must sit in sensitive paths | A separate noise warning |
| Secret-bearing filenames readable in the tree | Operator-set sensitive and protected paths | A scan for conventional secret names |
| No README, no lockfile, or no ignore file | No row | A warning |

A trial would list the new rows on `factory check` as warnings. Nothing here fails a job. Session findings (stuck loops, edits with no test run) are under Later, not this scan.

### 4. Resolution ladder for quota and provider failures

**Verdict:** trial (docs). **Extends:** [RM-074](../build-plan.md#feature-register) (Phase 2, planned) and [RM-101](../build-plan.md#feature-register) (Phase 1, implemented). **Size:** small.

The next binding skips bindings already tried and any the health tracker marks ineligible, prefers a different independence class when one was asked for, then takes the highest-ranked eligible binding, and returns nothing when none remain. While a run is waiting on a provider, the runtime also retries on its own: after 1 minute, 5 minutes and 15 minutes it repeats the last wait with no try cap. Each try re-reads quotas and sign-in and accepts the plan again. It stops when the runtime is closed, the run is no longer waiting on that decision, or a finite run has gone quiet. An error schedules another try. Repair counts and time limits are opt-in; unset ones do not stop the run.

Sources: [next binding](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/src/harness/failover.server.ts), [waiting retry](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/src/factory-runtime.server.ts), [retry helper](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/src/recovery/automatic-retry.shared.ts).

RM-101 already halts before a stage when a quota window is at the threshold, holds a mid-stage quota hit and resumes the session, steps down a model ladder when a fresh reading is under the threshold, and fails a stage held in three runs without finishing. RM-074 would route across labs by quota headroom. The table is the order to write down. It does not adopt the uncapped wait.

| Order | What happens |
| --- | --- |
| 1 | Re-read the quota windows and whether the provider is signed in. A window still at the threshold: wait for its reset. Do not start the stage. |
| 2 | A fresh reading under the threshold: retry the same session. |
| 3 | The provider is still failing: take the next unattempted eligible binding, preferring a different underlying vendor. |
| 4 | Stop and escalate to the operator when no eligible binding remains, or when this stage has already been held in three runs without finishing. Do not keep retrying on a timer. |

## Later

No detail. Not started.

- Deterministic transcript signals: a stuck loop (the same command failing with no change of approach) and edits with no test run. [Practice rules](https://github.com/Kalmantic/KalFactory-inspector/blob/bbae0ed454f487d845c172963c77143cdc379a39/packages/aidascore/src/rules/practices.ts). Feed [RM-110](../build-plan.md#feature-register) (Phase 2), then [RM-068](../build-plan.md#feature-register) and [RM-019](../build-plan.md#feature-register) (both Phase 5).
- Cross-job stage time, retries and stalls. The inspector shows those per station inside one run ([throughput](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/docs/throughput.md)). [RM-075](../build-plan.md#feature-register) (Phase 3) already shows per-job time-in-stage. The gap is aggregation across jobs, beside [RM-068](../build-plan.md#feature-register).
- A declarative pack: roles, gates and required receipts. [Pack shape](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/src/packs/pack.shared.ts). [RM-100](../build-plan.md#feature-register) (Phase 5).

## Not adopting

- Completion states "verified", "verified with gaps" and "delivered single path". A gap is not done. [Delivery labels](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/src/contracts.shared.ts). HSF stays fail-closed.
- Unlimited retries by default. The waiting-provider retry repeats its last delay with no cap, and unset generation, stall, timeout and wall-time limits do not stop a run. [Execution limits](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/src/execution-limits.shared.ts).
- Scheduled auto-selection of pull requests. A picker ranks open pull requests and can start work aimed at finishing one with no person waiting. [Auto-pick](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/src/factory-auto.shared.ts).
- Agents and plugins running on the host. The plugin install notes require the coding-agent CLIs on the host, and the plugin quickstart says backend plugin code runs unsandboxed on the host machine. [Plugin readme](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/README.md), [plugin quickstart](https://github.com/Kalmantic/KalFactory-core/blob/8c213146eaec455a1c1af3451bce51be526867a4/public-docs/plugins/index.md). HSF keeps job work in containers.
- The experimental plugin API. The same quickstart marks plugins as experimental, for personal local use, and not ready to distribute.
- Playbooks: a second workflow of reusable role instructions, station relationships and checks. [Plugin readme](https://github.com/Kalmantic/KalFactory-plugins/blob/5eefb2398d14c2a142ac57590077a9672d6a4326/README.md).

## Sources

Accessed 11 December 2026.

- [KalFactory-core](https://github.com/Kalmantic/KalFactory-core), commit `8c213146eaec455a1c1af3451bce51be526867a4`. Created 3 December 2026. MIT. No releases, no tags.
- [KalFactory-plugins](https://github.com/Kalmantic/KalFactory-plugins), commit `5eefb2398d14c2a142ac57590077a9672d6a4326`. Created 3 December 2026. MIT. No releases, no tags.
- [KalFactory-inspector](https://github.com/Kalmantic/KalFactory-inspector), commit `bbae0ed454f487d845c172963c77143cdc379a39`. Created 3 December 2026. MIT. No releases, no tags.
