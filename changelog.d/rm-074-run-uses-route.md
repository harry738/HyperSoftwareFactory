### Changed

- `RM-074`: `run` now runs the builder and holdout stages of a version 2 job on the models `route` recorded in `agents.builder` and `agents.holdout` (a null holdout keeps its agent file's model), and stops the job, naming the field, when a recorded ref cannot be parsed or its lab has no adapter. Version 1 jobs are unchanged.
