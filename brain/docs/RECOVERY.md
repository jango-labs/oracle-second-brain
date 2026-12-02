# Recovery

Pick the smallest scenario that fits.

## A. A processing run wrote something wrong
`jangobrain knowledge runs ~/JangoAI/brain/vault/Personal-Brain` -> find the run -> `jangobrain knowledge revert-run --run <id> <vault>`
(refuses if the vault has uncommitted edits or a later run touched the same notes; the reasons are printed). Then `jangobrain index sync`.
Or use git directly in the vault (`git log`, `git revert`).

## B. The search index is damaged or stale
It is derived data: `jangobrain index rebuild` (add `--no-vectors` if Ollama is down). `jangobrain sources rebuild-index` rebuilds the sources table from `records/`.

## C. A service will not start
`jangobrain service status`; read `logs/<name>.launchd.log`; `jangobrain service install <name>` re-creates the job. Services never depend on each other.

## D. Database corruption / accidental deletion of brain.db or the vault
1. Stop writers: `jangobrain service uninstall brain-worker` (and `brain-api`, `jango-ai`).
2. List snapshots: `jangobrain backup list`; pick the newest that is `verified` and `restore-tested`.
3. **Rehearse first** (always safe): `jangobrain backup restore <id> --into ~/restore-trial` rebuilds a full tree somewhere new; open it with
   `JANGO_ROOT=~/restore-trial jangobrain health` and `JANGO_ROOT=~/restore-trial jangobrain knowledge validate ~/restore-trial/brain/vault/Personal-Brain`.
4. Swap in what you need: copy `~/restore-trial/brain/data/sqlite/*.db` over the live files (move the broken ones aside, do not delete them), and/or move the restored
   `brain/vault/Personal-Brain` into place (`git clone` of the bundle gives full history). Records: `brain/sources/records/`.
5. `jangobrain index rebuild`, then `jangobrain service install all`, then `jangobrain sources verify`.

## E. The disk or the whole Mac is lost
Needs an external copy - **none exists yet** (see BACKUP.md). With Time Machine/NAS/off-site in place: reinstall per INSTALL.md, restore `~/JangoAI` from the copy,
restore the Keychain item `protected_key` from your password manager, `jangobrain token ensure` (new API tokens are fine), re-pull Ollama models, run `jangobrain backup restore-test`.

## F. Lost the Protected key
Protected files are unrecoverable by design. The rest of the Brain is unaffected.

## Verified so far
`backup restore-test` passes on the live system (restore into scratch dir, DB counts, vault commit, 0 validation errors, index rebuild, real query, originals vs manifest);
automated tests also prove it fails on corrupted bundles, lost originals and tampered files. **Not yet tested**: restore from an external/off-site copy (none exists).
