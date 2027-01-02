### Fixed

- `RM-006`: on Windows, the tests' shared git helper runs git again when it is refused a file it has just written, such as while a virus scanner holds it, instead of failing the test.
