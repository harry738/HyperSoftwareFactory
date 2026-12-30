### Fixed

- `RM-005`: a restarted launcher removes every container an earlier launcher left on its work volume before it takes a request, not only those of runs with test services or a dev server, so a leftover builder cannot write to a job's working copy beside its retry. It prints a line when Docker cannot list or remove them.
