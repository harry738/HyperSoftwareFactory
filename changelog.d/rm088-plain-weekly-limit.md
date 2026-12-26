### Fixed

- The CLI's plain "You've hit your weekly limit" error, which has no `API Error: 429`, is now a quota stop: `factory run` holds the job in its stage until the local reset time the message names, instead of trying every model on the ladder on each pass. Without a time it can read (a dated form, or an unknown time zone) the stop records no reset. One model's own limit still moves down the ladder (RM-088).
