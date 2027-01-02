### Added

- `RM-067`: the file side of Hermes, the Telegram relay (`deploy/hermes.py`, design slice 7a). It writes operator messages as inbox envelopes, each update once, sends `control`'s outbox messages in order through a send function it is given, keeps `hermes.json`, prunes what `control` has read, and tells the operator once, also across a restart, when `control` goes silent, stops scanning, is back, or reports a bad state. A second Hermes on the same folders is refused. It has no network code and no container yet, so nothing runs it.
