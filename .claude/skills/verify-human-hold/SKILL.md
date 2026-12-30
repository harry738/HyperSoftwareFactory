---
name: verify-human-hold
description: "Check every order of steps in which a factory job handed to a person could still be merged. Use when a change touches the hand-off, the `held` flag, feedback and CI rounds, retry, stop or merge in factory/bin/job, or the approve and merging steps in factory/bin/run."
---

# Verify the human hold

**Property.** Once the factory has handed a job to a person, it never merges that job until a person has answered.

**Harm.** Without it, a change the approver sent to a person (payments, permissions, a weakened criterion) reaches the base branch and nobody has looked at it.

It matters only where `unattended_merge` is on, which also needs the docker runner and the evidence gate.

## Run it

```bash
python .claude/skills/verify-human-hold/explore.py
```

It takes about three and a half minutes on code that keeps the property, and longer on code that does not or on a busy machine, needs only Python, and touches no GitHub, git, docker, model or factory home.

| Exit | Meaning | Do |
|---|---|---|
| 0 | Clean: exhaustively checked within the bounds | Nothing |
| 3 | Only findings listed under Known findings | Nothing new was found, which is less than clean: see Known findings |
| 1 | A `NEW VIOLATION`, whether or not known ones are there too | Read its trace, then the next section |
| 2 | No verdict: the search was cut short, or the harness broke | Never call it a pass |

It checks three things:

- **P1** `merge_when_allowed` is never reached while an answer is owed. An answer is owed from the moment the approver has written ESCALATE, however its run ended (the check counts it once it is in the job folder), or a command has moved the job to needs-human. A person's text through `cmd_feedback` settles everything owed. An approved `job retry` settles only the stop it names.
- **P2** When the approver answers and nothing fails, the job leaves approve in that step, and a held job goes to a person. Otherwise every run pays for another approver.
- **P3** Merges still happen: for a job never handed over, after an answer, after an answer to a held job, and after `job retry` of a stop in approve.

## A real bug or a harness error

Each numbered line of a trace is one command or run step, and the lines under it are what happened inside. It is a shortest trace.

1. Follow the trace in `factory/bin/job` and `factory/bin/run`. Those lines really ran. If each stand-in answer in it (approver, CI, GitHub, kill) can happen, it is a real bug: report the trace, and do not change the property or `KNOWN` to make it pass.
2. If a stand-in gave an answer the real function cannot give, it is a modelling error: fix that stand-in, and say so in the commit.
3. `HARNESS ERROR` with a traceback: the covered code now calls something with no stand-in (a new `gh` call, a new file operation), or the code itself crashed there. Read the last frame to tell which.

## Known findings

None. `main` at the sync commit is clean, by default and with `--wide`. The five ways a handed-over job could merge or stick were fixed by PR #598.

`KNOWN` in `explore.py` is for a real bug that is reported and not fixed yet: its entry gives exit 3 in place of 1. **Exit 3 can hide something:** a new break that loses the hand-off in the same way, or only after a known finding already lost it, prints as known. When a fix lands, delete its entries in the same change; the run names the ones it no longer sees.

## What it covers

Sync commit: `d652e9f`. To see whether the covered code moved since:

```bash
git diff d652e9f -- factory/bin/job factory/bin/run
```

| File | Real code that runs |
|---|---|
| `factory/bin/job` | `main`, `load`, `save`, `sync`, `advance`, `escalate`, `hand_to_human`, `check_reviews_done`, `route_reviewers`, `cmd_start`, `cmd_merge`, `merge_alone`, `cmd_feedback`, `cmd_pr_feedback`, `cmd_policy_round`, `cmd_merge_main`, `cmd_stop`, `cmd_retry` |
| `factory/bin/run` | `step` for gate, approve and merging; `run_agent` and `attempts` for the approver; `advance`, `stop`, `merge_main` |

**Replaced by stand-ins**, so not checked: the gate and the agents (every verdict is tried), `run.build` and `run.review` (they only write the verdict and call the real `job advance` or `job stop`), `run.watch` and `proc.collect` for the approver, the budget reservations and the quota reading, GitHub and git, `wait_for_ci` (it gives each of the real one's three kinds of reason, or none), the docker clone, evidence, `always_stop` (always empty), the red-base and line-stop rules, the job lock, and the file system of the jobs folder (kept in memory). `merge_when_allowed` is the P1 check.

**The approver's run** can write APPROVE, ESCALATE or nothing, and end cleanly, on a limit, with an error or with a passing API error; after an ESCALATE also on the usage limit, and with nothing written also because its model is unavailable. One step has at most two attempts per model and two models. A second attempt has fewer endings: clean, or a limit with nothing written.

**CI** can be green, fail, never start (billing), lose its runner, or fail only in a test file the change does not touch. The last two are re-run once per commit by the real code.

**Not modelled:** an ESCALATE that the approver wrote but the factory was killed before copying out of the container (`proc.rescue_decision` and `unseen` read it back; here they always find nothing), a run that loses its claim on the job, a head that moves past the reviewed one, a half-written file, two events in the same second, checks still pending, and the council.

**Bounds.** One job that starts in approve, round 1; `max_rounds` 3, 3 rounds, 2 hand-offs (a third ends the trace), 1 person act, and CI really failing at most once per head. Then one of three budgets per trace, because all of them in one takes far longer:

| Start | Faults | Conflicts | Policy rounds | CI kinds |
|---|---|---|---|---|
| 1 | 1 | 1 | 0 | green, failed |
| 2 | 0 | 2 | 0 | green, failed |
| 3 | 0 | 1 | 1 | all five |

A fault is a kill before any write or `gh` call, or an error from one `gh` call, in approve, merging or needs-human. A trace that needs, say, a fault and a policy round is outside the default run: `--together` puts every budget in one search, and `--rounds 4` adds a round. `--wide` lets build, gate and review steps fail too; run it before a change to `cmd_stop` or `advance` is merged. Give these a longer `--seconds`.

States that differ only in what no covered command acts on count as one; `key` lists what is left out, and `--full-key` turns that off. With `--rounds 2 --hand-offs 1` both ways found the same violations at `f54356e`, before the fixes, among them one P3 ("a held job is merged after a person answered") that two rounds are too few to reach.

Say "exhaustively checked within these bounds". It is not a proof for all cases.

## Change it

1. Run it before your change and keep the output.
2. For an intended change to the hand-off, change the stand-ins or `moves` in `explore.py` to match, never P1, P2 or P3 without the operator's yes. A new way to start a round or to merge needs a new line in `moves`. A new file or field the code reads must not be left out in `key`.
3. Show that it can still fail: in a scratch copy, delete `job["held"] = True` in `cmd_merge_main` and expect exit 1 with `merge-main started a round and recorded no hold`. The same line in `cmd_feedback` has a second guard, `automatic_round` in `advance`: with one of the two removed the run stays clean, with both it is exit 1. The copy needs `factory` and `.claude/agents` too.
4. Move the sync commit forward only after you have read the diff above and confirmed that the stand-ins and the table still describe the code.
