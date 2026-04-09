#!/usr/bin/env bash
# Build OAUTH_ISSUER_CONFIG_JSON (FastMCP: list of {issuer, jwks_uri}) from OIDC discovery.
# Usage:
#   ./scripts/oauth-issuer-from-discovery.sh https://YOUR_AUTHKIT_HOST
set -euo pipefail

if [[ "${1:-}" == "" || "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  echo "Usage: $0 <issuer-base-url>"
  echo "  Fetches <issuer>/.well-known/openid-configuration and prints one-element JSON array."
  exit 1
fi

BASE="${1%/}"
DISCOVERY="${BASE}/.well-known/openid-configuration"

TMP="$(mktemp)"
curl -sS -f -o "$TMP" "$DISCOVERY"
python3 -c '
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    d = json.load(f)
issuer = d["issuer"]
jwks = d["jwks_uri"]
print(json.dumps([{"issuer": issuer, "jwks_uri": jwks}]))
' "$TMP"
rm -f "$TMP"
