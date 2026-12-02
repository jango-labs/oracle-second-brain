#!/bin/sh
# Starts Jango AI (production build) on 127.0.0.1:8720. Secrets come from the macOS Keychain at start; nothing is stored in files.
cd "$(dirname "$0")" || exit 1
kc() { /usr/bin/security find-generic-password -s com.jango.brain -a "$1" -w 2>/dev/null; }
export BRAIN_TOKEN="$(kc api_token_admin)"
export JANGO_UI_PIN="$(kc ui_pin)"
export JANGO_UI_SECRET="$(kc ui_cookie_secret)"
export BRAIN_URL="${BRAIN_URL:-http://127.0.0.1:8710}"
export NODE_ENV=production
if [ -z "$BRAIN_TOKEN" ]; then echo "no admin token in Keychain; run: jangobrain token ensure" >&2; sleep 30; exit 1; fi
exec /usr/local/bin/node node_modules/next/dist/bin/next start -H 127.0.0.1 -p "${PORT:-8720}"
