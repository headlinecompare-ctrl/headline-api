#!/usr/bin/env bash
# Build dist/lambda.zip: application code + Linux/arm64 wheels + the RDS CA bundle.
#
# Works from any OS: uv downloads manylinux aarch64 wheels regardless of the host, so a
# Mac laptop and the ubuntu GitHub runner produce the same artifact. File timestamps are
# normalised so unchanged code yields an identical zip (and Terraform sees no diff).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build/lambda"
DIST="$ROOT/dist"
RDS_CA_URL="https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem"

rm -rf "$BUILD" && mkdir -p "$BUILD" "$DIST"

echo "==> Resolving runtime dependencies from uv.lock"
uv export --frozen --no-dev --no-emit-project --no-hashes --format requirements-txt \
  > "$ROOT/build/requirements.txt"

echo "==> Installing Linux arm64 wheels for Python 3.13"
uv pip install \
  --quiet \
  --target "$BUILD" \
  --python-version 3.13 \
  --python-platform aarch64-manylinux_2_28 \
  --only-binary :all: \
  -r "$ROOT/build/requirements.txt"

echo "==> Copying application code"
cp -R "$ROOT/src/headline_api" "$BUILD/headline_api"
find "$BUILD" -type d -name "__pycache__" -prune -exec rm -rf {} +

echo "==> Bundling the RDS certificate authority (for verify-full TLS)"
mkdir -p "$BUILD/headline_api/certs"
curl -sSfL "$RDS_CA_URL" -o "$BUILD/headline_api/certs/rds-global-bundle.pem"
grep -q "BEGIN CERTIFICATE" "$BUILD/headline_api/certs/rds-global-bundle.pem"

echo "==> Making everything readable by the Lambda runtime user (it is not root)"
find "$BUILD" -type d -exec chmod 755 {} +
find "$BUILD" -type f -exec chmod 644 {} +

echo "==> Zipping"
find "$BUILD" -exec touch -t 198001010000 {} +
rm -f "$DIST/lambda.zip"
(cd "$BUILD" && find . -type f | LC_ALL=C sort | zip -q -X -@ "$DIST/lambda.zip")

echo "==> Built $DIST/lambda.zip ($(du -h "$DIST/lambda.zip" | cut -f1))"
