# Runbook: rotating the evidence signer

How to replace the key that signs evidence bundles (`RM-091`), and how to revoke one you no longer trust. The bundle format is in [evidence-bundle-v3.md](../contracts/evidence-bundle-v3.md); the code is `factory/bin/evidence.py`.

Commands assume the container deploy, run from the repo root with `dc` short for `docker compose -f deploy/compose.yaml` ([deploy/README.md](../../deploy/README.md)). `dc exec control` starts in `/home/factory`, so `factory-home/` is `$FACTORY_HOME`. On a host install, run the same commands in `$FACTORY_HOME` without the `dc exec control sh -c '...'` wrapper.

## What exists

| File in `$FACTORY_HOME` | What it is | Who uses it |
|---|---|---|
| `evidence-signing-key` | ed25519 private key, no passphrase, owner-only. Made on the first bundle write if missing | `evidence.write` signs with it (`ssh-keygen -Y sign -n hsf-evidence`) |
| `evidence-signing-key.pub` | its public key, `<type> <key> hsf-evidence` | `ssh-keygen` 8.1 and 8.2 need it beside the key to sign |
| `evidence.allowed_signers` | the trusted public keys, one per line: `hsf-evidence namespaces="hsf-evidence" <type> <key>` | `evidence.verify` (`ssh-keygen -Y verify -I hsf-evidence -n hsf-evidence`): `factory evidence verify`, `factory status <project> <issue>`, `factory evidence deploy-check`, the `evidence_gate` merge stop, the dashboard badge |
| `evidence.key` | version 2 HMAC key, if the home is old. Never made any more | verify of version 2 bundles only; the merge stop and `factory evidence deploy-check` refuse version 2 |

Rules from the code that shape every step below:

- The engine writes `evidence.allowed_signers` only when it is missing, and never rewrites it. Lines you add stay.
- Every line in it is trusted. Verify passes if any line's key made the signature.
- Each write checks its new signature against `evidence.allowed_signers` and writes no bundle if it fails (`the new evidence bundle would not verify, so it was not written`). The job goes on; only the bundle is missing, and with `evidence_gate` on the job stops before merge.
- If `evidence-signing-key` is missing, the next write makes a fresh key. Because `evidence.allowed_signers` already exists, that key is not trusted and every write then fails. So never delete the key without putting its replacement in place.

## Rotate (planned)

1. **Stop signing.** Bundles are written by `factory/bin/job` during runs. Create each project's stop file and wait for its run to end (see [emergency-stop.md](emergency-stop.md), steps 1 and 5):

   ```sh
   dc exec control sh -c 'for p in $(ls factory-home/projects); do touch factory-home/work/$p/stop; done'
   dc exec control sh -c 'tail -n 3 factory-home/work/*/loop.log'   # wait for: loop: stop file found, stopping
   ```

   Do not run a `factory job` command by hand until step 6.

2. **Back up the trust file.**

   ```sh
   dc exec control sh -c 'cd factory-home && cp -p evidence.allowed_signers evidence.allowed_signers.bak'
   ```

3. **Make the new key** under a temporary name, the same way `evidence.py` makes one:

   ```sh
   dc exec control sh -c 'cd factory-home && ssh-keygen -q -t ed25519 -N "" -C hsf-evidence -f evidence-signing-key.new'
   ```

4. **Add the new key, keep the old one.** Append its line; the old line stays, so bundles already signed still verify:

   ```sh
   dc exec control sh -c 'cd factory-home && printf "hsf-evidence namespaces=\"hsf-evidence\" %s\n" "$(cut -d" " -f1,2 evidence-signing-key.new.pub)" >> evidence.allowed_signers && cat evidence.allowed_signers'
   ```

   Expect two lines, both starting `hsf-evidence namespaces="hsf-evidence" ssh-ed25519`.

5. **Swap the keys.** The engine reads `evidence-signing-key` and its `.pub` at each write:

   ```sh
   dc exec control sh -c 'cd factory-home && mv evidence-signing-key evidence-signing-key.old && mv evidence-signing-key.pub evidence-signing-key.old.pub && mv evidence-signing-key.new evidence-signing-key && mv evidence-signing-key.new.pub evidence-signing-key.pub'
   ```

6. **Resume.** Remove the stop files and restart `control` ([emergency-stop.md](emergency-stop.md), Resume). The next bundle written is signed with the new key; check it as in [Verify a bundle](#verify-a-bundle).

7. **Find bundles still signed with the old key.** Put only the new line in a scratch trust file and check every bundle against it; `evidence.verify` reads only `evidence.allowed_signers` (and, for version 2, `evidence.key`) from the folder it is given:

   ```sh
   dc exec control sh -c 'cd factory-home && mkdir -p rotation-check && tail -n 1 evidence.allowed_signers > rotation-check/evidence.allowed_signers'
   dc exec control python -c "
   import json, pathlib, sys
   sys.path.insert(0, '/opt/factory/factory/bin'); import evidence
   for b in sorted(pathlib.Path('factory-home/work').glob('*/jobs/*/evidence-bundle.json')):
       print(b.parent.parent.parent.name + '/' + b.parent.name, evidence.verify('factory-home/rotation-check', json.loads(b.read_text()), b.parent) or 'OK')
   "
   ```

   `OK` is signed with the new key. `the signature does not match ...` is signed with the old one (or is bad for another reason: check it with `factory evidence verify`).

8. **In-flight jobs.** A job's bundle is written again when its PR is opened or updated and at review -> approve. So an active job moves to the new key at its next push or approval. A job that waits (`needs-human`, `merging`, a held job) keeps its old-key bundle. While the old line is trusted nothing changes for it. Once you remove the line, with `evidence_gate` on, `job merge` stops it with `evidence bundle: the signature does not match ...` and it goes to `needs-human`; `job feedback` (or a `/factory` PR comment) starts a round that writes a new bundle. There is no command that only re-signs a bundle (see [Gap](#gap)).

9. **Retire the old key.** Keep the old line while any commit whose bundle it signed may still be deployed or rolled back to: without the line, `factory evidence deploy-check` refuses that commit, and there is no command that re-signs its bundle. When step 7 lists no bundle you still need to merge, deploy or roll back to, move the old line out of the trust file into a retired file that nothing in the engine reads, and delete the old private key:

   ```sh
   dc exec control sh -c 'cd factory-home && mkdir -p retired-signers && head -n 1 evidence.allowed_signers >> retired-signers/evidence.allowed_signers && sed -i 1d evidence.allowed_signers && cat evidence.allowed_signers'
   dc exec control sh -c 'cd factory-home && rm evidence-signing-key.old evidence-signing-key.old.pub evidence.allowed_signers.bak && rm -r rotation-check'
   ```

   Check that the one line left is the new key's (compare with `cut -d" " -f1,2 evidence-signing-key.pub`). If the file had more than two lines, edit it by hand instead of `head`/`sed`.

10. **Restart the dashboard** if it runs (`dc --profile console restart console`, or the host dashboard). It caches each bundle's result until the bundle file changes, so without a restart a bundle signed by the removed key still shows `pass`.

## Revoke a suspected-compromised signer

Treat a signing key as compromised when anything other than `control` (or the host user, in local mode) may have read `evidence-signing-key`. Anyone holding it can sign a bundle that verifies.

1. **Stop everything** with [emergency-stop.md](emergency-stop.md). Freeze merging there too.
2. **Distrust the key at once.** Remove its line from `evidence.allowed_signers` (edit the file; keep a copy of the line in your private notes, not in a file the engine reads). With no line left, every verify fails closed with `the signature does not match` until step 3.
3. **Make and trust a new key:** steps 3 to 5 of [Rotate](#rotate-planned), then delete the compromised `evidence-signing-key.old` and `.old.pub`. Do not keep the old line, and do not move it to `retired-signers/`.
4. **Delete `evidence.key`** if it exists. Whoever read the signing key could read it too, and it would let them make version 2 bundles that `factory evidence verify` accepts (the merge stop and `factory evidence deploy-check` refuse version 2, but the other readers do not).
5. **Treat every bundle that key signed as unverified,** including honest ones. A signature carries no trusted time, so a bundle signed before the compromise cannot be told from a forged one. For merged PRs, review the merge commit on GitHub. For waiting jobs, start a new round (`job feedback`) so they get a new bundle.
6. **Restart the dashboard** (step 10 above).
7. A stolen signing key means the factory home was read. In the container deploy `control` also holds `GH_TOKEN`, and `CLAUDE_CODE_OAUTH_TOKEN` when it is set for `control`: replace those in `deploy/.env` and revoke the old ones where they were issued.

## Verify a bundle

```sh
dc exec control factory evidence verify <project>/<job>
```

- Pass prints `<path>: OK, <n> entries for commit <sha>, digest <digest>` and exits 0. The digest matches the one in the round's PR comment (`Evidence bundle: <digest> for commit <sha>`).
- Fail exits 1 with `factory: <path>: <problem>`, for example `the signature does not match: the bundle was not signed by a key in .../evidence.allowed_signers`.
- `dc exec control factory status <project> <issue>` gives the same result as `evidence_check` (`verified`, `failed` or `absent`, with the reason), and `evidence` only when the bundle is for the current round.

To check an old bundle against a retired key (for an audit after step 9 of Rotate), point `evidence.verify` at the retired folder:

```sh
dc exec control python -c "
import json, sys
sys.path.insert(0, '/opt/factory/factory/bin'); import evidence
d = 'factory-home/work/<project>/jobs/<job>/'
print(evidence.verify('factory-home/retired-signers', json.load(open(d + 'evidence-bundle.json')), d) or 'OK')
"
```

## Gap

What the code does not do yet. Each line names the smallest addition; none is built.

- **No rotate command.** The steps above are by hand. Smallest addition: `factory evidence rotate` that takes every project's `run.lock` (as `deploy/update.py` does), runs steps 3 to 5, and prints the new public key.
- **No revocation list.** Distrust is only "remove the line"; a restored backup of `evidence.allowed_signers` trusts the key again. `ssh-keygen -Y verify` accepts `-r <revocation file>`, but `evidence.ssh_problem` does not pass it. Smallest addition: pass `-r $FACTORY_HOME/evidence.revoked` when that file exists (a KRL made with `ssh-keygen -k`).
- **No re-sign command.** A waiting job keeps its old-key bundle until a new round. Smallest addition: a `job evidence <job>` command that calls `write_evidence(job)` for the job's current round.
- **Dashboard cache ignores the trust file.** `bundle_check` in `scripts/factory-dashboard.py` caches by the bundle's mtime and size only. Smallest addition: add the mtime of `evidence.allowed_signers` to the cache key.
- **The private key is readable outside `control`.** `launcher` and `console` mount `factory-home` read-only and run as the same user (10001) as `control`, so both can read `evidence-signing-key`; job containers cannot. Smallest addition: keep the key in a subfolder of the home and mount an empty tmpfs over that subfolder in `launcher` and `console`.
