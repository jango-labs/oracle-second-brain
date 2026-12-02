# Backup

## What is protected today (layers)
1. **Knowledge history**: the vault is a git repo; every processing run and every approval is a commit tagged with its run id (`git log`); `jangobrain knowledge revert-run` undoes a run when safe.
2. **Snapshots** (`~/JangoAI/brain/snapshots/<UTC id>/`, daily 03:30 by launchd): consistent copies of `brain.db` and `conversations.db` (SQLite backup API),
   the vault as a `git bundle --all` (full history; uncommitted Obsidian edits are committed first), `source-records.tar.gz` (source metadata),
   `sources-manifest.json` (SHA-256 of every original), `protected.tar.gz` (**ciphertext only**), `config.tar.gz`, and `manifest.json` (hashes, counts, vault commit).
   Excluded because rebuildable: indexes, normalized text, logs, temp. Excluded because secret: the Keychain (incl. the Protected key) and `config/shortcuts/`.
   Originals are listed by hash by default; `jangobrain backup snapshot --originals` also keeps a free APFS clone of them inside the snapshot.
3. **Verification**: every snapshot is re-hashed, SQLite `integrity_check`ed and bundle-verified right after creation.
4. **Restore test**: `jangobrain backup restore-test` restores into a scratch directory, opens the databases, validates the vault, rebuilds the search index, runs a real
   query and compares originals with the manifest. It runs automatically each Sunday; Brain Health warns if no snapshot has been restore-tested or the last test is >14 days old.
   A snapshot is only trusted once it has passed it (status shown in `jangobrain backup list`).
5. Retention: keep the newest 14 snapshots, never pruning below 3 *verified* ones.

## What is NOT protected yet (be honest with yourself)
* **No Time Machine destination is configured** and there is no NAS or off-site copy. Snapshots live on the same SSD, so they protect against mistakes and
  corruption, **not against disk loss, theft or fire**.
* **The Protected key lives only in your Keychain.** If it is lost, protected data cannot be decrypted. Store a copy of it in your password manager
  (`security find-generic-password -s com.jango.brain -a protected_key -w`) - this is a USER ACTION; never put it in a snapshot or a file in this tree.
* Original source files are only as safe as the SSD until Time Machine/NAS exists (the manifest detects loss but cannot recreate files).

## Plan: Time Machine + NAS + off-site (no hardware assumed)
* **Time Machine** (do this first; needs a drive you choose): add a destination in System Settings. Exclusions are unnecessary for correctness but save space:
  `~/JangoAI/brain/data/index`, `~/JangoAI/brain/data/normalized`, `~/JangoAI/temp`, `~/JangoAI/logs`, `~/JangoAI/apps/*/.venv`, `~/JangoAI/apps/jango-ai/node_modules`,
  `~/JangoAI/apps/jango-ai/.next`, `~/JangoAI/models/ollama` (re-downloadable). Everything else under `~/JangoAI` is irreplaceable.
* **NAS**: when chosen, point `paths.sources_dir` at a NAS share *only after* copying and verifying (`jangobrain sources verify`), and keep a second copy of snapshots there
  (rsync `brain/snapshots/` nightly). RAID is availability, not backup: keep Time Machine/off-site as well.
* **Encrypted off-site**: encrypt before upload (e.g. `restic`/`age` to cloud storage) the *snapshot directory + sources*; the Protected files are already ciphertext but the key must be stored separately.
  Do not claim recovery until a restore from the off-site copy has been tested the same way (`backup restore --into` + `restore-test`).

---
# NAS backup (a NAS shared with other computers) - how it works and how to set it up

The Brain copies itself to the NAS every night at 04:15 (after the 03:30 snapshot) and verifies the copy by re-hashing it.
It writes **only** inside `<share>/JangoAI-backup/`, **never deletes** anything on the NAS, refuses to run if the share is not a separate disk,
refuses if the folder would grow past `backup.max_gb` (default 100) or the NAS is nearly full, and Brain Health warns if the NAS is unmounted, the last copy failed or is >48 h old.
`jangobrain backup mirror-restore-test` proves the Brain can be rebuilt **from the NAS copy alone** (rehearsed on a real separate disk).

## Set up (shared NAS: keep the Mac's backup separate from your PC's data)
1. **On the NAS**: create a dedicated shared folder (e.g. `JangoBackup`) and a dedicated user for the Mac (e.g. `jango-mac`). Give **only that user** read/write on it; give the PC's user no access.
   Reason: the copy contains your original documents/emails in readable form (Protected files are encrypted, the key is not copied). Make sure SMB is enabled. Do not enable recycle-bin auto-purge for this share.
2. **On the Mac**: Finder -> Go -> Connect to Server -> `smb://<nas-name>.local/JangoBackup` (or the NAS IP) -> sign in as `jango-mac` and tick **Remember this password in my keychain**.
3. Add it to **System Settings -> General -> Login Items** (drag the mounted share in) so it reconnects after a reboot.
4. Tell the Brain where it is (edit `~/JangoAI/config/brain.yaml`):
   ```yaml
   backup:
     mirror_dir: /Volumes/Backup/Brain-Backup   # a folder INSIDE the mounted share (create it first)
     mirror_url: smb://<nas-name>.local/JangoBackup          # lets the nightly job re-mount it with your Keychain login
     max_gb: 100                                             # cap, since the NAS is shared
   ```
5. `jangobrain service install mirror` (nightly job), then run it once by hand: `jangobrain backup mirror`, then `jangobrain backup mirror-restore-test`.
6. Restart `brain-api` so Health shows it: `jangobrain service restart brain-api`.

## Time Machine on the same NAS (covers the whole Mac, not just the Brain)
Give Time Machine **its own share with a size quota** (UGOS lets you enable Time Machine on an SMB share and set a limit) so it cannot eat the space your PC needs. Whole-Mac backups are far larger than the Brain (the Brain itself is only a few MB plus your originals and 12 GB of re-downloadable models).
The Brain mirror above is still worth keeping: it is small, verified, restore-tested, and independent of Time Machine.

## Still your job
Store the Protected key (if you create one) in your password manager. For protection against fire/theft, also keep an encrypted off-site copy of the NAS folder (BACKUP.md plan above).
