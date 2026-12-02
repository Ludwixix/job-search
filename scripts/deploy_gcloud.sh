#!/usr/bin/env bash
set -euo pipefail

DRY_RUN=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=true
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/google-cloud-sdk/bin:$PATH"
REGION="${GCP_REGION:-australia-southeast1}"
SERVICE="${GCP_SERVICE:-job-command-center}"
PROTECTED_HTML="$ROOT/app/protected/index.html"

echo "1) Rebuilding Command Center & password-protected bundle..."
python3 "$ROOT/scripts/build_dashboard.py"

echo "2) Running mandatory R2 guardrail preflight..."
python3 "$ROOT/scripts/guardrail_check.py" --root "$ROOT"

echo "3) Verifying encrypted bundle ($PROTECTED_HTML)..."
if [[ ! -s "$PROTECTED_HTML" ]]; then
  echo "Encrypted bundle missing or empty: $PROTECTED_HTML" >&2
  exit 1
fi
if ! grep -q 'AES-GCM' "$PROTECTED_HTML" || ! grep -q 'PBKDF2' "$PROTECTED_HTML"; then
  echo "Encrypted bundle does not contain expected WebCrypto markers (AES-GCM / PBKDF2): $PROTECTED_HTML" >&2
  exit 1
fi

print_git_sync_note() {
  if command -v git >/dev/null 2>&1 && git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    local dirty
    dirty="$(git -C "$ROOT" status --short 2>/dev/null || true)"
    if [[ -n "$dirty" ]]; then
      echo "Git note: uncommitted updates present (data/.jcc_passphrase stays gitignored). Commit & push with:"
      echo "  git add -A && git commit -m \"Update Job Command Center\" && git push origin main"
    else
      echo "Git note: working tree clean (push any local commits with: git push origin main)."
    fi
  fi
}

if [[ "$DRY_RUN" == "true" ]]; then
  echo "Dry-run preflight passed: build, R2 guardrails, and encrypted bundle verified."
  print_git_sync_note
  exit 0
fi

if ! command -v gcloud >/dev/null 2>&1; then
  echo "gcloud CLI not found. Install it with: brew install --cask gcloud-cli" >&2
  exit 1
fi

PROJECT="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"
if [[ -z "${PROJECT}" || "${PROJECT}" == "(unset)" ]]; then
  echo "No GCP project set. Run: gcloud config set project YOUR_PROJECT_ID" >&2
  exit 1
fi

cp "$PROTECTED_HTML" "$ROOT/deploy/index.html"

echo "4) Deploying HTTPS site to Google Cloud Run ($SERVICE in $REGION, project $PROJECT)..."
gcloud run deploy "$SERVICE" \
  --project "$PROJECT" \
  --region "$REGION" \
  --source "$ROOT/deploy" \
  --allow-unauthenticated \
  --port 8080 \
  --min-instances 0 \
  --max-instances 1 \
  --memory 128Mi

print_git_sync_note
