### Added

- `RM-067`: the Telegram side of Hermes (`deploy/hermes.py`, design slice 7b). It long-polls `getUpdates`, passes on only text messages of the one operator in the one private chat, and sends `control`'s messages with `sendMessage` as plain text. A failed call is tried again after a growing wait or the time Telegram asks for, each of the two calls on its own. A message that Telegram refuses is named to the operator and does not hold back the next; a chat that refuses everything keeps the messages waiting. The bot token is in no file and no log. No compose service starts Hermes yet.
