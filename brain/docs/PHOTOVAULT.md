# PhotoVault integration

## Status
The Brain side of the integration is implemented; it activates when a PhotoVault instance exposing the search API below is configured. No PhotoVault code or data is included in this repository.

## Design (implemented, waiting for PhotoVault to provide the API)
PhotoVault stays authoritative for **final edited JPEGs**; the Brain stores no copies and never touches PhotoVault's database or files.
* Brain side (done): `connectors/photovault.py` client + `GET /v1/photos/search?q=` + MCP `search_photos` + Jango AI **Photos** filter. Results are references (id, title,
  date, location, subjects/species, people, camera, lens, EXIF summary, keywords, description, trip, url) shown as live evidence with `photovault:<id>` source ids.
  Unavailable PhotoVault degrades to a note ("PhotoVault is not configured/reachable"). Responses are whitelisted to the fields above.
* **Lightroom RAW and catalogs are never ingested**: the source repository refuses `.cr2 .cr3 .nef .arw .dng .raf .orf .rw2 ... .lrcat .lrdata .lrlibrary` (HTTP 415 / `ForbiddenSource`),
  and the client drops any RAW filename PhotoVault might return. Tested.

## API contract PhotoVault needs to expose (read-only, loopback, ideally an isolated new module)
```
GET  /photos/search?q=<text>&limit=<n>   ->  {"photos": [ {id, filename, title?, date?, location?, subjects?[], people?[], camera?, lens?, exif?{}, keywords?[], description?, trip?, url?} ]}
GET  /photos/{id}                        ->  one photo (same fields)       (optional: GET /photos/{id}/thumbnail)
Auth: optional bearer token (store with: jangobrain secret set photovault_token)
Bind: 127.0.0.1:8740 (reserved)
```
Only final edited JPEG metadata; no RAW paths; no write endpoints. If PhotoVault must be changed to add this, it should be an isolated, reversible module that does not alter photo data -
propose the diff first. Enable on the Brain side with `connectors.photovault: {enabled: true, base_url: http://127.0.0.1:8740}` and restart `brain-api`.
(A Brain-side alternative, if PhotoVault keeps a SQLite catalog, is a read-only adapter implementing the same `search()` interface; that needs the schema audit above.)
