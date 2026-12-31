# Noor suite home (NMIS registry) + the four stage CLIs, one container.
# Listens on 127.0.0.1:5310 only (principle V, FR-009): run it with network_mode: host
# and reach it through an SSH tunnel. No secret is baked into the image.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8
WORKDIR /opt/noor
# Arabic OCR for scanned booklet pages (image pages only; text pages never go through it).
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-ara \
    && rm -rf /var/lib/apt/lists/*  # scan:allow=path.posix_home
COPY packages ./packages
COPY platforms/nmis/noor_registry ./platforms/nmis/noor_registry
COPY platforms/atpas ./platforms/atpas
COPY platforms/jouready ./platforms/jouready
COPY platforms/quick-analysis ./platforms/quick-analysis
COPY platforms/radar ./platforms/radar
COPY config ./config
COPY samples ./samples
COPY tests/support/no_network ./tests/support/no_network
COPY deploy/entrypoint.sh ./deploy/entrypoint.sh
RUN pip install --no-cache-dir flask jsonschema python-docx "pypdf==7.4.2" "pypdfium2==5.16.1" "pillow==13.0.0" "cryptography==50.0.2" "gunicorn==23.0.0" \
    && pip install --no-cache-dir -e packages/noor_contracts -e packages/noor_identity \
       -e packages/noor_sso/python \
    && useradd --create-home --uid 10001 noor \
    && mkdir -p /data && chown noor:noor /data \
    && chmod +x deploy/entrypoint.sh
ENV PYTHONPATH=/opt/noor/tests/support/no_network:/opt/noor/platforms/nmis:/opt/noor/packages/noor_identity:/opt/noor/packages/noor_sso/python:/opt/noor/packages/noor_runtime \
    NOOR_NETGUARD=1
USER noor
ENTRYPOINT ["/opt/noor/deploy/entrypoint.sh"]
