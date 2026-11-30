# The roadmap file

A project's roadmap is one JSON file the operator writes and keeps: the items of work, how much each is worth, what each depends on, and which are closed. `factory roadmap <project> check` checks that the file follows the format below. The design behind it is [docs/specs/2026-11-29-roadmap-sync-design.md](../docs/specs/2026-11-29-roadmap-sync-design.md).

## Where it lives

`$FACTORY_HOME/projects/<project>/roadmap.json`, next to the project's `config.json`. It is never in a repo: like the rest of the factory home, it can name a real project and its plans.

## Example

```json
{
  "version": 1,
  "stages": ["R1", "R2", "R3"],
  "current_stage": "R1",
  "scoring": {"value": 1, "confidence": 1, "effort": 1},
  "items": [
    {
      "id": "R1.7",
      "title": "PR policy",
      "stage": "R1",
      "value": 4,
      "confidence": 0.8,
      "effort": 5,
      "depends_on": ["R1.3"],
      "blocker": false,
      "pinned": false,
      "never_queue": false,
      "source": "import",
      "closed": null,
      "evidence": [],
      "notes": ""
    },
    {
      "id": "R1.3",
      "title": "CI failure classes",
      "stage": "R1",
      "value": 5,
      "confidence": 0.6,
      "effort": 8,
      "depends_on": [],
      "blocker": true,
      "pinned": false,
      "never_queue": false,
      "source": "operator",
      "closed": {"as": "superseded", "reason": "split into smaller items"},
      "evidence": [{"level": "release gate met", "ref": "your-org/project-alpha#12"}],
      "notes": "Placeholder content."
    }
  ]
}
```

## Top-level fields

| Field | Required | Rule |
|---|---|---|
| `version` | yes | The integer `1`. Not `1.0`, `"1"` or `true` |
| `stages` | with `current_stage` | A non-empty list of distinct, non-empty strings. A project with no stages leaves out both `stages` and `current_stage` |
| `current_stage` | with `stages` | One of `stages` |
| `scoring` | yes | An object with exactly `value`, `confidence` and `effort`, each a number of zero or more |
| `items` | yes | A list of items. It may be empty |
| `snapshot` | no | A string: the file in the project's repo that carries a published copy of the roadmap table |

## Item fields

Every field is required except `stage`.

| Field | Rule |
|---|---|
| `id` | A string of ASCII letters, digits, `.` and `-`, starting with a capital letter and containing a digit, such as `R1.7`. Unique in the file |
| `title` | A non-empty string |
| `stage` | Optional. One of `stages`; a file with no `stages` has no item `stage` |
| `value` | An integer from 1 to 5 |
| `confidence` | A number from 0 to 1 |
| `effort` | An integer, one of 1, 2, 3, 5, 8, 13 |
| `depends_on` | A list of IDs of items in this file. No cycles, and no item depends on itself |
| `blocker` | `true` or `false`: a safety or CI blocker |
| `pinned` | `true` or `false`: the operator's override |
| `never_queue` | `true` or `false`: the operator's block |
| `source` | One of `operator`, `import`, `review-followup`, `failed-job`, `ci`, `external` |
| `closed` | `null`, `{"as": "done"}`, or `{"as": "superseded"}` with an optional string `reason` |
| `evidence` | A list, possibly empty, of `{"level": ..., "ref": ...}` with `level` one of `real-project verified` and `release gate met`, and `ref` a string |
| `notes` | A string, possibly empty |

Numbers that must be whole are JSON integers (`4`, not `4.0`), and a boolean never counts as a number. The flags take only `true` and `false`: `0`, `1`, `"true"` and `null` are refused.

## Refused fields

A file with `status` or `score`, at the top level or on an item, is invalid. Status and score are computed from GitHub and the job records; a written copy would go stale and contradict them. Any other field the format does not name is refused too, at the top level, on an item, and inside `scoring`, `closed` and `evidence` entries, so a misspelt `pinned` is reported instead of being silently ignored.

## The command

```bash
python factory/bin/factory roadmap project-alpha check
```

It reads only `roadmap.json`: it runs no `gh` and no `git` and writes nothing.

| Exit | Output |
|---|---|
| 0 | `ok: <path>` |
| 1 | The file is missing or is not readable JSON: one line with its path |
| 1 | The file breaks the format: one line per problem, every problem in one run, the top level first and then the items in file order |

A top-level problem is `<field>: <what is wrong>`. An item problem is `<item id>: <field>: <what is wrong>`; an item without a usable `id` is named `items[<index>]`, counting from 0. For example:

```text
version: must be the integer 1, not 2
R1.7: pined: not an item field
R1.7: depends_on: R9.9 is not an item in this file
```

`factory roadmap sync` and `factory roadmap view` are not built yet.
