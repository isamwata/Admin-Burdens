#!/bin/bash
# Deploy Cloud Run Job (batch_ingest) + Cloud Scheduler (monthly trigger)
#
# Run once:
#   bash deploy_job.sh

set -e

# Load .env if present
if [ -f "$(dirname "$0")/.env" ]; then
  export $(grep -v '^#' "$(dirname "$0")/.env" | xargs)
fi

PROJECT_ID="admin-burdens-prod"
REGION="europe-west1"
JOB_NAME="batch-ingest"
IMAGE="gcr.io/${PROJECT_ID}/${JOB_NAME}"
SCHEDULER_JOB="monthly-staatsblad-ingest"

# ── STEP 1: Build and push image ──────────────────────────────────────────────
echo "Building job image..."
# Write a temporary cloudbuild config that uses Dockerfile.job
cat > /tmp/cloudbuild_job.yaml <<EOF
steps:
  - name: 'gcr.io/cloud-builders/docker'
    args: ['build', '-t', '${IMAGE}', '-f', 'Dockerfile.job', '.']
    timeout: 1500s
images:
  - '${IMAGE}'
timeout: 1500s
EOF

gcloud builds submit \
  --config /tmp/cloudbuild_job.yaml \
  --timeout=25m \
  .

# ── STEP 2: Create (or update) the Cloud Run Job ──────────────────────────────
echo "Deploying Cloud Run Job..."
DB_VARS="POSTGRES_HOST=${POSTGRES_HOST},POSTGRES_DATABASE=${POSTGRES_DATABASE},POSTGRES_USER=${POSTGRES_USER},POSTGRES_PASSWORD=${POSTGRES_PASSWORD},POSTGRES_PORT=${POSTGRES_PORT:-25060},POSTGRES_SSLMODE=${POSTGRES_SSLMODE:-require}"

gcloud run jobs create "${JOB_NAME}" \
  --image "${IMAGE}" \
  --region "${REGION}" \
  --memory 8Gi \
  --cpu 2 \
  --tasks 3 \
  --parallelism 3 \
  --task-timeout 86400s \
  --max-retries 2 \
  --set-env-vars "${DB_VARS}" \
  --args="--start,1997-06" \
  2>/dev/null || \
gcloud run jobs update "${JOB_NAME}" \
  --image "${IMAGE}" \
  --region "${REGION}" \
  --memory 8Gi \
  --cpu 2 \
  --tasks 3 \
  --parallelism 3 \
  --task-timeout 86400s \
  --max-retries 2 \
  --set-env-vars "${DB_VARS}" \
  --args="--start,1997-06"

# Set API key separately to avoid special-character mangling
gcloud run jobs update "${JOB_NAME}" \
  --region "${REGION}" \
  --update-env-vars "OPENAI_API_KEY=${OPENAI_API_KEY}"

echo ""
echo "✅  Deployment complete"
echo ""
echo "── TEST (dry-run — lists pending months, no scraping or DB writes) ──"
echo "  gcloud run jobs execute ${JOB_NAME} --region ${REGION} \\"
echo "    --args=\"--start,1997-06,--dry-run\""
echo ""
echo "── ONE-TIME RE-RUN (resets scrape_log + reprocesses all months) ────"
echo "  NOTE: uses --force to pick up documents previously filtered by"
echo "  the old word-count limit. Safe — ON CONFLICT guards against duplicates."
echo "  gcloud run jobs execute ${JOB_NAME} --region ${REGION} \\"
echo "    --args=\"--start,1997-06,--force\""
echo ""
echo "── FUTURE SCHEDULED RUNS (normal incremental, no --force) ──────────"
echo "  gcloud run jobs execute ${JOB_NAME} --region ${REGION}"
echo ""
echo "── Monitor executions ───────────────────────────────────────────────"
echo "  gcloud run jobs executions list --job ${JOB_NAME} --region ${REGION}"
echo "  gcloud run jobs executions describe <EXECUTION_NAME> --region ${REGION}"
