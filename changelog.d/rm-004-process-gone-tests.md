### Fixed

- `RM-004`: two engine tests no longer fail at random. A process that ends while a test looks at it counts as gone, and the dev server tests wait up to 10 seconds for the server to end instead of a fixed 2 seconds.
