#!/bin/sh
# First run: create keys, passwords, the synthetic demo data and a fresh database under /data.
# Later runs: reuse them. Nothing here leaves the container except through 127.0.0.1:5310.
set -eu
umask 077
DATA="${NOOR_DEPLOY_DATA:-/data}"
ROOT="${NOOR_ROOT:-/opt/noor}"
mkdir -p "$DATA/secrets" "$DATA/db" "$DATA/exchange" "$DATA/identity" "$DATA/atpas-content"
ENV_FILE="$DATA/secrets/noor.env"
if [ ! -f "$ENV_FILE" ]; then
  python - "$ENV_FILE" <<'PY'
import secrets, sys
names = ["NOOR_SECRET_KEY", "NOOR_PW_PROPOSAL_MANAGER", "NOOR_PW_REVIEW_APPROVER",
         "NOOR_PW_MEMBER", "NOOR_PW_VIEWER"]
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    for name in names:
        fh.write(f"{name}={secrets.token_urlsafe(48 if name == 'NOOR_SECRET_KEY' else 18)}\n")
PY
fi
set -a; . "$ENV_FILE"; set +a
[ -f "$DATA/secrets/home_signing.pem" ] || python -m noor_registry.keys generate --out-dir "$DATA/secrets"
[ -f "$DATA/identity/profile.json" ] || cp -r $ROOT/config/identity/noor/. "$DATA/identity/"
# The sample library is refreshed on each deploy while it is still the sample (its text says so);
# a real library put in its place is never touched.
for f in activities.json codes_registry.json; do
  if [ ! -f "$DATA/atpas-content/$f" ] || grep -q -e "نص مصطنع للعينة" -e "Synthetic codes registry" "$DATA/atpas-content/$f"; then
    cp $ROOT/samples/synthetic/tender-001/activities/$f "$DATA/atpas-content/"
  fi
done
[ -f "$DATA/radar.sqlite" ] || python -c "import sys; sys.path.insert(0,'$ROOT/platforms/radar'); from radar_bridge.synthetic import create; create('$DATA/radar.sqlite')"
[ -f "$DATA/exchange/rfp.docx" ] || python $ROOT/samples/synthetic/tender-001/make_docs.py "$DATA/exchange" >/dev/null
[ -f "$DATA/exchange/cand.json" ] || cp $ROOT/samples/synthetic/tender-001/tender-candidate.json "$DATA/exchange/cand.json"
export NOOR_DATA_DIR="$DATA/db" NOOR_EXCHANGE_DIR="$DATA/exchange" NOOR_IDENTITY_DIR="$DATA/identity" \
       NOOR_HOME_SIGNING_KEY_FILE="$DATA/secrets/home_signing.pem" NOOR_ATPAS_CONTENT_DIR="$DATA/atpas-content" \
       NOOR_RADAR_DB="$DATA/radar.sqlite"
python -m noor_identity build --identity-dir "$NOOR_IDENTITY_DIR" >/dev/null
[ -f "$NOOR_DATA_DIR/noor.sqlite3" ] || python -m noor_registry.seed
if python -c "import sys; from noor_registry.booklet import ocr_engine; sys.exit(0 if ocr_engine() else 1)"; then
  echo "noor: Arabic OCR ready (tesseract ara)"
else
  echo "noor: Arabic OCR not available; scanned pages will be listed for the owner"
fi
# One process (the pre-login CSRF tokens live in memory), a few threads, logs to stdout.
exec python -m gunicorn --bind 127.0.0.1:5310 --workers 1 --threads 4 --timeout 120 \
  --access-logfile - --error-logfile - "noor_registry.app:create_app()"
