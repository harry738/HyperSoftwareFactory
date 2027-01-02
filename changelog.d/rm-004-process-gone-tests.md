### Fixed

- `RM-004`: the engine tests handle two timing problems. A process that ends while a test looks at it counts as gone, and the dev server tests wait up to 10 seconds for the server to end instead of a fixed 2 seconds. That covers a slow exit; a stopped process ID that another process has taken over can still fail the test.
