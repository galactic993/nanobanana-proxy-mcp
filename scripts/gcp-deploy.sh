#!/usr/bin/env bash
# Deploy nanobanana-proxy to Cloud Run (project must be set: gcloud config set project ...).
set -euo pipefail

PROJECT="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-nanobanana-proxy}"
IMAGE_TAG="${IMAGE_TAG:-v1}"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/nanobanana/${SERVICE}:${IMAGE_TAG}"
SA="${SERVICE}@${PROJECT}.iam.gserviceaccount.com"
KMS="projects/${PROJECT}/locations/${REGION}/keyRings/nanobanana/cryptoKeys/api-key-dek"
BUCKET="${PROJECT}-gen-images"

echo "Project=$PROJECT Region=$REGION Image=$IMAGE"

gcloud builds submit --tag "$IMAGE" --project="$PROJECT" "$(dirname "$0")/.."

gcloud run deploy "$SERVICE" \
  --image="$IMAGE" \
  --region="$REGION" \
  --project="$PROJECT" \
  --service-account="$SA" \
  --port=8080 \
  --memory=1Gi \
  --cpu=1 \
  --timeout=75 \
  --concurrency=8 \
  --min-instances=0 \
  --max-instances=20 \
  --set-env-vars="GCP_PROJECT=${PROJECT},GCS_BUCKET=${BUCKET},GCP_KMS_KEY_NAME=${KMS},ENABLE_DEBUG_HTTP_API=false,TRUST_X_FORWARDED_FOR=true" \
  --set-secrets="TENANT_HASH_SALT=nanobanana-tenant-salt:latest,DEV_STATIC_MCP_TOKENS_JSON=nanobanana-dev-mcp-tokens:latest" \
  --project="$PROJECT"

# Claude connector (OAuth JWT / RemoteAuthProvider): after first deploy, run:
#   ./scripts/apply-claude-oauth-cloud-run.sh https://<your-authkit-or-idp-base-url>
# or: ./scripts/apply-claude-oauth-cloud-run.sh --file ./oauth-issuer-config.local.json
# That replaces dev static tokens with OAUTH_ISSUER_CONFIG_JSON from Secret Manager.

URL="$(gcloud run services describe "$SERVICE" --region="$REGION" --project="$PROJECT" --format='value(status.url)')"
echo "Setting PUBLIC_BASE_URL=$URL"
gcloud run services update "$SERVICE" \
  --region="$REGION" \
  --project="$PROJECT" \
  --set-env-vars="GCP_PROJECT=${PROJECT},GCS_BUCKET=${BUCKET},GCP_KMS_KEY_NAME=${KMS},ENABLE_DEBUG_HTTP_API=false,TRUST_X_FORWARDED_FOR=true,PUBLIC_BASE_URL=${URL}"

echo "Done. Service URL: $URL"
echo "If MCP must be reachable without Google login, allow unauthenticated invoke (requires org policy):"
echo "  gcloud run services add-iam-policy-binding $SERVICE --region=$REGION --member=allUsers --role=roles/run.invoker"
