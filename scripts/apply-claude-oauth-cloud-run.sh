#!/usr/bin/env bash
# Create/update Secret Manager payload and switch Cloud Run to Claude OAuth mode:
# - OAUTH_ISSUER_CONFIG_JSON from secret nanobanana-oauth-issuer-config
# - removes DEV_STATIC_MCP_TOKENS_JSON (static MCP tokens must be empty for JWT auth)
#
# Usage:
#   ./scripts/apply-claude-oauth-cloud-run.sh <issuer-base-url>
#   ./scripts/apply-claude-oauth-cloud-run.sh --file /path/to/oauth-issuer-config.json
#
# Env:
#   PROJECT (default: gcloud config), REGION (default: us-central1), SERVICE (default: nanobanana-proxy)
set -euo pipefail

PROJECT="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-nanobanana-proxy}"
SECRET_NAME="${OAUTH_ISSUER_SECRET_NAME:-nanobanana-oauth-issuer-config}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

payload_to_file() {
  if [[ "${1:-}" == "--file" ]]; then
    local f="${2:?path required}"
    [[ -f "$f" ]] || { echo "File not found: $f" >&2; exit 1; }
    cp "$f" /tmp/oauth-issuer-config.json
    return
  fi
  local issuer_base="${1:?issuer base URL required}"
  "$ROOT/scripts/oauth-issuer-from-discovery.sh" "$issuer_base" >/tmp/oauth-issuer-config.json
}

if [[ "${1:-}" == "--file" ]]; then
  payload_to_file --file "${2:?}"
else
  payload_to_file "${1:?issuer or --file required}"
fi

echo "Issuer config (first 200 chars):"
head -c 200 /tmp/oauth-issuer-config.json
echo "..."

if gcloud secrets describe "$SECRET_NAME" --project="$PROJECT" &>/dev/null; then
  gcloud secrets versions add "$SECRET_NAME" --project="$PROJECT" --data-file=/tmp/oauth-issuer-config.json
else
  gcloud secrets create "$SECRET_NAME" --project="$PROJECT" --data-file=/tmp/oauth-issuer-config.json
fi
rm -f /tmp/oauth-issuer-config.json

URL="$(gcloud run services describe "$SERVICE" --region="$REGION" --project="$PROJECT" --format='value(status.url)')"

gcloud run services update "$SERVICE" \
  --region="$REGION" \
  --project="$PROJECT" \
  --set-secrets="TENANT_HASH_SALT=nanobanana-tenant-salt:latest,OAUTH_ISSUER_CONFIG_JSON=${SECRET_NAME}:latest" \
  --set-env-vars="GCP_PROJECT=${PROJECT},GCS_BUCKET=${PROJECT}-gen-images,GCP_KMS_KEY_NAME=projects/${PROJECT}/locations/${REGION}/keyRings/nanobanana/cryptoKeys/api-key-dek,ENABLE_DEBUG_HTTP_API=false,TRUST_X_FORWARDED_FOR=true,PUBLIC_BASE_URL=${URL}"

echo "Updated $SERVICE with OAuth issuer secret. PUBLIC_BASE_URL=$URL"
echo "Removed DEV_STATIC_MCP_TOKENS_JSON from this service (JWT / RemoteAuthProvider mode)."
echo "When using WorkOS AuthKit for Claude, re-run this script with your AuthKit base URL, e.g.:"
echo "  $0 https://YOUR_SUBDOMAIN.authkit.app"
