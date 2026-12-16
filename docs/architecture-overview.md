# How HyperSoftwareFactory works

You label a GitHub issue. A script walks it through fixed stages, an AI agent does the work inside each stage, and by default a person merges the result.

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#091b23","primaryColor":"#18343d","primaryTextColor":"#e3eeef","primaryBorderColor":"#55e6bc","lineColor":"#7bb7e4","secondaryColor":"#10262f","tertiaryColor":"#10262f","clusterBkg":"#10262f","clusterBorder":"#3d7470","edgeLabelBackground":"#10262f","fontFamily":"monospace"}}}%%
flowchart TB
    subgraph YOU["YOU"]
        direction LR
        ISSUE["Write an issue<br/>label it <b>factory</b>"]
        DECIDE["Read the evidence<br/>merge, send back or reject"]
    end

    GH[("<b>GitHub</b><br/>issues, PRs, CI")]

    subgraph CTRL["TRUSTED: plain scripts"]
        LOOP["<b>control</b> (factory run)<br/>decides every next step, no model does<br/>holds the GitHub token"]
        LAUNCH["<b>launcher</b><br/>starts a fresh container per stage<br/>no network, no tokens"]
        LOG[("Event log, costs,<br/>evidence bundle")]
        LOOP --> LAUNCH
        LOOP --> LOG
    end

    subgraph JOB["UNTRUSTED: job containers, no GitHub token, no real model key"]
        direction LR
        A["<b>Intake</b><br/>how risky is it?<br/><i>agent</i>"]
        B["<b>Spec</b><br/>what does done mean?<br/><i>agent</i>"]
        C["<b>Holdouts</b><br/>write hidden tests<br/><i>agent, opt-in</i>"]
        D["<b>Build</b><br/>write the code<br/><i>agent</i>"]
        E["<b>Gate</b><br/>run the tests<br/>+ hidden tests, if on<br/><i>script</i>"]
        F["<b>Review</b><br/>code, security, UI<br/>read-only<br/><i>agents</i>"]
        G["<b>Approve</b><br/>approve or escalate<br/><i>agent</i>"]
        A --> B --> C --> D --> E --> F --> G
        E -. "tests fail" .-> D
        F -. "changes wanted" .-> D
    end

    subgraph NET["THE WAYS OUT OF A JOB CONTAINER"]
        direction LR
        EM["<b>egress-model</b><br/>agents only<br/>adds the real Claude login"] --> CL["Claude"]
        EJ["<b>egress-jobs</b><br/>allowlist"] --> PK["Package registries"]
    end

    POLICY{"<b>POLICY</b> (a script)<br/>approved?<br/>no risky paths?<br/>auto-merge switched on?"}
    AUTO["Re-test on latest main<br/>wait for green CI"]
    MERGED(["Merged"])

    ISSUE --> GH
    GH -- "queued issue" --> LOOP
    LAUNCH --> A
    D -. "control pushes a draft PR<br/>after each build" .-> GH
    JOB -- "model calls" --> EM
    JOB -- "installs" --> EJ
    G --> POLICY
    POLICY -- "yes to all" --> AUTO --> MERGED
    POLICY -- "otherwise (the default)" --> DECIDE
    LOOP -. "out of rounds, blocked<br/>or over budget" .-> DECIDE
    DECIDE --> MERGED

    classDef you fill:#18343d,stroke:#e8bc70,color:#e3eeef
    classDef trusted fill:#18343d,stroke:#55e6bc,color:#e3eeef
    classDef untrusted fill:#18343d,stroke:#f27e75,color:#e3eeef
    classDef net fill:#18343d,stroke:#7bb7e4,color:#e3eeef
    class ISSUE,DECIDE you
    class LOOP,LAUNCH,LOG,AUTO trusted
    class A,B,C,D,E,F,G untrusted
    class EM,EJ,CL,PK net
```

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
