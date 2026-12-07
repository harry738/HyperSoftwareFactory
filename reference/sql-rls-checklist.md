# SQL and row-level security checklist

A project that stores user data in a SQL database pastes this list into the security rules section of its own `AGENTS.md` (or `CLAUDE.md`) and adapts the wording to its stack (`RM-081`). The security reviewer reads the project's `AGENTS.md` rules, and a change that breaks one is a CHANGES.

Keep it in the project. Do not copy it into `.claude/agents/`: the stage agents serve every project, so they stay free of any database product or policy syntax, and `factory/test_agents_neutral.py` fails if one appears there.

## Checklist

1. Row-level security is on for every table that holds user data, from the migration that creates it. A new user table without it is a CHANGES.
2. Each such table has a policy per operation (read, insert, update, delete), each checking that the caller owns the row or has a stated role. No blanket allow-all policy.
3. The privileged, policy-bypassing database key or role is used only in server code. It never appears in client code, browser bundles, mobile apps or public environment variables.
4. Queries are parameterised. No user input is concatenated or formatted into SQL text, including table and column names.
5. Every migration is reviewed for dropped, disabled or loosened policies, and for new tables, views or functions that skip them.
6. Application roles have the least privilege they need: no superuser or owner role at run time, and functions that run with their owner's rights are rare and reviewed.
7. Tests show that a second user cannot read, change or delete the first user's rows, for every table the change touches.
