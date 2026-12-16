### Added

- `RM-094`: the dashboard's Settings drawer has `PAUSE`, `RESUME` and `SYNC` buttons for a factory-home project, shown wherever the job drawer shows `RETRY` and `STOP`. Each POSTs `<slug>/pause`, `<slug>/resume` or `<slug>/sync` for a preview, asks the operator to confirm what it showed, and only then sends back the approval the preview gave. No new endpoint; the server still refuses every POST in read-only mode and from a non-loopback client.
