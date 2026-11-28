#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/google-cloud-sdk/bin:$PATH"
REGION="${GCP_REGION:-australia-southeast1}"
SERVICE="${GCP_SERVICE:-job-command-center}"
PROJECT="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"

if ! command -v gcloud >/dev/null 2>&1; then
  echo "gcloud CLI not found. Install it with: brew install --cask gcloud-cli" >&2
  exit 1
fi

if [[ -z "${PROJECT}" || "${PROJECT}" == "(unset)" ]]; then
  echo "No GCP project set. Run: gcloud config set project YOUR_PROJECT_ID" >&2
  exit 1
fi

echo "1) Rebuilding Command Center & password-protected bundle..."
python3 "$ROOT/scripts/build_dashboard.py"
cp "$ROOT/app/protected/index.html" "$ROOT/deploy/index.html"

echo "2) Deploying HTTPS site to Google Cloud Run ($SERVICE in $REGION, project $PROJECT)..."
gcloud run deploy "$SERVICE" \
  --project "$PROJECT" \
  --region "$REGION" \
  --source "$ROOT/deploy" \
  --allow-unauthenticated \
  --port 8080 \
  --min-instances 0 \
  --max-instances 1 \
  --memory 128Mi
