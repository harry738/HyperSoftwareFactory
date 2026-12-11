### Fixed

- `RM-099`: bench scoring runs through the launcher's `checks` role in docker mode, in a job container that mounts only the score checkout, so code on a PR branch cannot read later tasks' hidden tests or change the project's `checks.sh` or `setup.sh`; the suite `image` option and the bench's own `docker run` are gone.
- `RM-099`: bench scoring deletes `.pyc` files, refuses a folder at a harness path (unresolved), and its default test command imports the real pytest before the checkout goes on the path; a timed-out run stops everything it started.
- `RM-099`: a bench run stopped after paid tasks reports an error with the resume command, so a loop smoke run keeps its claim instead of paying again.
