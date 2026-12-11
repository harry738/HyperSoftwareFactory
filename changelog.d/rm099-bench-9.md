### Fixed

- `RM-099`: bench scoring runs as the gate checks a commit: the project's `setup.sh` (launcher role `setup-gate`), then the tests (`checks`), each in a job container that mounts the score checkout, with its own git objects, and a package cache, so code on a PR branch cannot read later tasks' hidden tests or change the project's `checks.sh` or `setup.sh`; the suite `image` option and the bench's own `docker run` are gone. A container that never ran its script (a launcher refusal, docker failing to start it) is an error; `setup.sh` failing on the branch is unresolved.
- `RM-099`: bench scoring deletes `.pyc` files, refuses a folder at a harness path (unresolved), and its default test command imports the real pytest before the checkout goes on the path; a timed-out run stops everything it started.
- `RM-099`: a bench run stopped after paid tasks reports an error with the resume command, so a loop smoke run keeps its claim instead of paying again.
