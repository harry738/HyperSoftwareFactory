### Security

- `RM-005`: `factory run` refuses to start when the central `config.json` has no `runner`, and prints the mode it runs in; `factory check` shows it too. Before, a missing or misspelled key ran every agent on the host with no isolation and said nothing. **Before you update:** a home without the key must add `"runner": "docker"`, or `"local"` to keep running on the host.
