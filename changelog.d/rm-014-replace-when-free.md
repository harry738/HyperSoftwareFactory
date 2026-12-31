### Fixed

- `RM-014`: on Windows, the wait of up to 2 seconds for a file another process holds open now also covers the signed evidence bundle and its signing files, the job claim, the red-base and stopped-check records, the budget reservations and the MCP tool record, not only `job.json`. A held evidence bundle no longer sends a job whose gate passed to `needs-human`. A file that stays held still raises the error.
