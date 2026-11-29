# Security

Gold Bias is a personal, single-user app. This file covers what it protects, how, and what's left. It was
written after the 2026-11-29 audit (AUDIT_REPORT.md §8).

## What is being protected

- **The app's data:** calls, history, AI write-ups, alerts. It is published, encrypted, to GitHub Pages and the Cloudflare Worker.
- **The ability to start runs** (the in-app Run buttons) and to upload new data to the Worker.
- **Secrets:** the app password, Gemini API key, GitHub token and Android signing key. They are never in the repository.

## Out of scope

- **Trading:** the app never places trades.
- **The public code:** the repository is public (free GitHub Pages and Actions require it).
- **Market data:** it comes from public sources and is not secret.

## Threat model

| Who | Can | Protected by |
|---|---|---|
| Anyone on the internet | Download the encrypted `state.enc` / `data.enc`, read the code, call the Worker | Encryption; signed requests |
| Someone guessing the password offline | Try passwords against the public encrypted files | Key stretching (600k PBKDF2) plus password strength |
| Someone who captured one signed Run request | Re-send it | Single-use signatures, 5-minute expiry, cooldown |
| Hostile text in a news feed | Get rendered in the page | HTML escaping, http(s)-only links, Content-Security-Policy |
| A compromised GitHub Action release | Run code in CI with the repo token | Third-party actions pinned to commit SHAs; minimal permissions |
| A compromised Python package release | Run code in the cloud run (which holds the secrets) | Exact versions in `requirements.lock` |
| Someone with a rooted or stolen phone | Read app-private storage | Out of scope; see the limitations below |

## Encryption (`vault.py`; browser `decryptBlob`; Android `Vault.java`)

- **Cipher:** AES-256-GCM with a key derived by PBKDF2-SHA256. A random 16-byte salt and 12-byte IV are generated for every file (`os.urandom`), so an IV is never reused under the same key.
- **Rounds:** 600,000 since 2026-11-29 (OWASP 2023 guidance; previously 310,000). The count is stored in each file and every reader takes it from there, so older files still open. Readers refuse unknown formats and round counts outside 100k–5M.
- **Integrity:** the GCM tag is checked on every decrypt. A wrong password, or any change to the ciphertext, tag, IV or salt, fails cleanly with no partial output (`tests/test_vault.py`).
- **Main remaining risk:** the files are public, so their safety rests on the password being hard to guess. **A long random password or a passphrase of 4+ random words** makes offline guessing impractical even at GPU speed; a short or personal one doesn't. Changing it means updating the `APP_PASSWORD` secret and re-entering it on each device.

## Run requests and data uploads (`trigger/worker.js`, `trigger/auth.js`)

- **Signing:** requests are signed as HMAC-SHA256(`RUN_KEY`, message), where `RUN_KEY` = SHA-256("gold-bias-run:" + password) is stored as a Worker secret. The password itself is never sent.
- **`/run`:**
  - the signature is valid for 5 minutes and **works once**: a replay gets 409;
  - each task has a **20-second cooldown** (429);
  - both are enforced in the Durable Object, which handles one request at a time, so concurrent duplicates can't both pass.
- **`/state` upload:** signed over the body's SHA-256, and must be newer than the stored copy (409 otherwise).
- **CORS** allows only the app's own origin (browsers only; it isn't an access control).
- **Tested** in `trigger/auth.test.js`, and against the live Worker on 2026-11-29: valid 200, replay 409, cooldown 429, forged 401.

## Web page (`static/index.html`)

- **Content-Security-Policy:** scripts, connections, fonts and images only from the site itself, the Worker and Google Fonts. Even if hostile text got into the page, it couldn't load outside code or send data elsewhere. `'unsafe-inline'` is needed because the app is one inline-script page.
- **Feed text:** everything from feeds and the AI is HTML-escaped. News links must be `http(s)`; anything else (e.g. `javascript:`) becomes `#`.
- **Known limitation:** the password is kept in the browser's `localStorage` (`gb_pw`) so the page can decrypt on each visit. Any script running in the page could read it. The CSP above is what stops such a script from sending it out. The alternative, typing the password on every visit, was judged not worth the inconvenience for a personal app.

## Android app

- **WebView:**
  - loads only the app's own site; any other link opens in the normal browser;
  - the JavaScript bridge exposes one method, `setPw`, which only accepts a password;
  - no file access is enabled, and certificate checks are never bypassed.
- **Password storage:** the background checker keeps the password in app-private `SharedPreferences` (`allowBackup=false`).
  - Moving it to the Android Keystore was considered and **not done**: the same app-private storage already holds the WebView's `localStorage` copy, so the gain would be small.
  - Both are readable only on a rooted or compromised phone.
- **Signing key:** `release.p12`. It lives in GitHub secrets and in an encrypted backup (`backup_key.py`). APKs are delivered only through a temporary random link that is deleted after install, never as a public release.

## GitHub Actions

- **Permissions:** `contents: write` only where needed (publishing the `pages` branch; the monthly re-test commit). The Android and test workflows are read-only.
- **No pull-request triggers,** so outside code never runs with secrets.
- **Third-party actions** (`gradle/actions`, `reactivecircus/android-emulator-runner`) are pinned to commit SHAs. GitHub's own `actions/*` are pinned to major versions.
- **Python packages** are pinned in `requirements.lock`.
- **Secrets:** written to `.env` only inside the runner, never echoed. The published folder is built fresh (no `.git`, no `.env`), and the push token is masked in logs.

## Local server (`server.py`, optional)

- Binds to `127.0.0.1` only.
- Its session cookie is derived from the password (changing the password signs every device out) and lasts 180 days.
- It trusts `X-Forwarded-Proto` only to set the cookie's Secure flag.
- Fine for localhost use. Don't expose it to a network without a proper reverse proxy and shorter sessions.

## Reporting

A personal project: problems go to the owner directly.
