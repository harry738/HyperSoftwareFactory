# How HyperSoftwareFactory works

You label a GitHub issue. A script walks it through fixed stages, an AI agent does the work inside each stage, and by default a person merges the result.

![How a job moves through HSF: you label an issue, control sends it through intake, spec, build, gate, review and approve in job containers, and policy either hands it to you to merge or auto-merges if the project opted in. Job containers reach only Claude and allowlisted package registries, through proxies.](assets/architecture-overview.svg)

## Reading it

1. **You** decide what gets built, by labelling an issue. By default you also decide what merges.
2. **Control** is the foreman: ordinary Python that chooses every next step. It's the only part with the GitHub token, and reaches GitHub through its own allowlisted proxy.
3. **The stages** are where the work happens, each in a throwaway container. The builder never reviews its own work, and if a project turns on holdouts, it never sees those tests either.
4. **The ways out** of a job container are two proxies. Agents can reach Claude and the allowlisted package registries; script stages like the gate reach only the registries.
5. **Policy** has the last word. Risky paths always stop for a person, and auto-merge is off unless a project turns it on.

## The three ideas underneath

- **Scripts decide, agents do.** A model can write bad code, but it can't skip a step.
- **The builder is never the judge.** Tests and separate reviewers judge it.
- **Credentials stay outside.** There's no GitHub token or Claude login where agent-written code runs. A compromised agent could still burn model quota, or try to leak data through an allowed registry.

> This shows docker mode. In local mode the same stages run on your machine, with no container sandbox.

More detail: the README's [Architecture](../README.md#06--architecture) section.
