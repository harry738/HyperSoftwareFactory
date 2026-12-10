### Changed

- `RM-088`: `factory/bin/run` builds its `claude -p` argv through `harness.claude_command`, which gains prompt, system-prompt file, denied tools, allowed tools, MCP grants, extra dirs, resume and `which`-lookup arguments; the argv a stage gets is unchanged.
