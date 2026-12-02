# Jango Capture on iPhone / iPad

Goal: **Share -> Save to Jango Brain -> (optional "Why am I saving this?") -> Send**, over Tailscale only.

## How it works
* Endpoint: `POST https://your-mac.your-tailnet.ts.net:10000/api/capture/share` (HTTPS via Tailscale Serve; reachable only from your tailnet).
* Auth: `Authorization: Bearer <capture token>`. This token is **capture-only**: it can add items to the inbox pipeline and nothing else (cannot read, approve or retry).
* One tolerant endpoint accepts whatever the Share Sheet gives it as multipart form fields `file`, `url`, `text`, plus `user_context` (the "why") and `channel`:
  a link -> clean web snapshot (or video metadata + captions); selected text/clipboard -> note; image/screenshot/PDF/document -> preserved original then processed;
  a title followed by a URL (Safari/News share) -> web capture. Real files win over a URL; a downloaded page accompanying a URL is replaced by the Brain's own clean snapshot.
  RAW photos (CR3, NEF, ARW, DNG...) and Lightroom catalogs are refused (HTTP 415). Duplicates are detected by hash (your new note is kept, nothing is created twice).
* Lower-level endpoints also exist: `/api/capture/file`, `/api/capture/text`, `/api/capture/url`.

## Option 1 - import the generated Shortcut (fastest; **not yet verified on a device**)
A signed file was generated on the Mac: `~/JangoAI/config/shortcuts/Save to Jango Brain.shortcut` (accepted by Apple's `shortcuts sign`; it embeds the capture token, mode 0600).
1. AirDrop it to your iPhone/iPad (or iCloud Drive) and open it -> **Add Shortcut**. If iOS refuses, use Option 2.
2. In the Shortcut's settings ("i"), make sure **Show in Share Sheet** is on.
3. Test: Safari -> Share -> **Save to Jango Brain** -> type a reason (or leave blank) -> Done. A "Saved" notification appears; it shows up under Jango AI -> Today -> Recent captures within a minute.
Regenerate after rotating the token or changing the hostname: `.venv/bin/python tools/make_shortcut.py https://your-mac.your-tailnet.ts.net:10000`.

## Option 2 - build it by hand (no secret stored in a file you AirDrop)
Shortcuts app -> **+** -> name it **Save to Jango Brain**. In the shortcut settings: **Show in Share Sheet** on; accepted types: URLs, Safari web pages, Articles, Text, Images, PDFs, Files.
Add these actions in order:
1. **Ask for Input** - prompt `Why am I saving this? (optional)`, type Text.
2. **Get Contents of URL** - URL `https://your-mac.your-tailnet.ts.net:10000/api/capture/share`
   * Method **POST**, Request Body **Form**
   * Header: `Authorization` = `Bearer ` + your capture token (get it with `jangobrain token show capture` on the Mac; paste once)
   * Form fields: `file` = **File** -> *Shortcut Input*; `url` = **Text** -> *Shortcut Input*; `text` = **Text** -> *Shortcut Input*; `user_context` = **Text** -> *Provided Input*; `channel` = Text `shortcut`
3. **Show Notification** - "Saved to Jango Brain".
Voice note: add a **Dictate Text** action before step 1 and use its result for `user_context` (iOS transcribes on-device; the Brain stores your words as context).

## Troubleshooting
* "Could not connect": Tailscale must be Connected on the phone. `https://your-mac.your-tailnet.ts.net:10000/dashboard` should open in Safari.
* 401: token changed (regenerate the Shortcut). 415: a RAW/catalog file. 413: over 500 MB.
* Check on the Mac: `jangobrain sources list`, Review queue for failures.

## From the app
Jango AI -> **Capture** (link, text, file/photo, voice note). The PWA is installable (Safari -> Share -> Add to Home Screen) over the HTTPS tailnet URL.
Voice notes recorded in the app are stored with the item; automatic transcription is **not** installed (deferred), so audio is kept but not read.
