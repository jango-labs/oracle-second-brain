# Protected knowledge

Categories: **health, finance, insurance, tax, legal, identity**. A separate encrypted store with its own in-memory retrieval; it is not part of the vault, the normal
index or any MCP/Shortcut path.

* **Storage**: `~/JangoAI/brain/protected/<category>/<id>.rec` (record: minimized chunks, safe fields, embeddings) and `<id>.orig` (the original file), each AES-256-GCM sealed
  (fresh nonce per file, AAD = category/id, so records cannot be swapped). Directory 0700, files 0600. Key: Keychain item `protected_key` (created once; creation refuses to overwrite).
* **Minimization before anything is stored or embedded**: SSN, Luhn-valid card numbers, IBAN, and labelled passport/account/policy/licence/tax-ID numbers become `[ID ****1234]`.
  Useful low-risk facts are kept (e.g. `passport_expiry: 2031-04-02`). Full identifiers are not indexed.
* **Retrieval**: decrypts records in memory and scores keywords + cosine similarity (embeddings computed by the *local* model). No plaintext index exists on disk.
* **Deliberate access only**: `POST /v1/protected/search`, or Ask with `"protected": ["health"]`. Admin token + (in Jango AI) a PIN-gated 15-minute unlock; if no PIN is configured it is disabled.
  Normal search, "Everything", MCP and agents never include it. Protected Q&A is always temporary (not stored, not promoted, not learned from) and **refused unless the provider is local**.
* **Detection during ordinary ingestion**: if a captured document contains such identifiers the Brain does *not* analyse it, add it to the search index or extract knowledge from it;
  it creates a review item. Choosing **Move to Protected** encrypts it, *verifies by decrypting and hashing*, then removes the plaintext copy, record, normalized text and index entries
  (a tombstone keeps the hash so the same file is detected as a duplicate and not re-stored). Choosing **Keep** leaves it preserved but unanalysed.
* **Deletion** of protected records is not available to automation.

## USER ACTION REQUIRED
1. `jangobrain ui-pin set` (4-12 digits), then `jangobrain service restart jango-ai` - enables the unlock in the app.
2. Create the key once, when you decide to use Protected: `jangobrain protected init`. It is **deliberately not created yet**, so no protected data can exist before you have a plan to back the key up.
3. **Back up the key** in your password manager (`security find-generic-password -s com.jango.brain -a protected_key -w`). Without it the data is unrecoverable (BACKUP.md).
