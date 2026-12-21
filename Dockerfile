# Experimental Ubuntu 24.04 Core/UI only. Not a release Dockerfile.
# Retains native dpkg status and does not modify the pinned Qdrant variant.
FROM ghcr.io/astral-sh/uv:0.9.7@sha256:ba4857bf2a068e9bc0e64eed8563b065908a4cd6bfb66b531a9c424c8e25e142 AS uv
# The minimal Ubuntu base omits its CA bundle. Borrow a pinned public trust
# bundle only for bootstrap; the final bundle is Ubuntu's signed package.
FROM docker.io/library/python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS bootstrap-certs
FROM docker.io/library/ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391 AS python-base
ARG UBUNTU_APT_SNAPSHOT=20261217T000000Z
RUN --mount=type=bind,from=bootstrap-certs,source=/etc/ssl/certs/ca-certificates.crt,target=/tmp/bootstrap-ca-certificates.crt,ro \
    apt-get --snapshot "$UBUNTU_APT_SNAPSHOT" -o Acquire::https::CaInfo=/tmp/bootstrap-ca-certificates.crt update \
 && DEBIAN_FRONTEND=noninteractive apt-get --snapshot "$UBUNTU_APT_SNAPSHOT" \
    -o Acquire::https::CaInfo=/tmp/bootstrap-ca-certificates.crt install -y --no-install-recommends \
    ca-certificates python3.12 libstdc++6 libgcc-s1 \
    libc6=2.39-0ubuntu8.13 libc-bin=2.39-0ubuntu8.13 \
    login=1:4.13+dfsg1-4ubuntu3.4 passwd=1:4.13+dfsg1-4ubuntu3.4 \
 && test -s /etc/ssl/certs/ca-certificates.crt \
 && test -s /var/lib/dpkg/status \
 && dpkg-query -W python3.12 libc6 libc-bin libstdc++6 libgcc-s1 \
 && test "$(dpkg-query -W -f='${Version}' libc6)" = "2.39-0ubuntu8.13" \
 && test "$(dpkg-query -W -f='${Version}' libc-bin)" = "2.39-0ubuntu8.13" \
 && test "$(dpkg-query -W -f='${Version}' login)" = "1:4.13+dfsg1-4ubuntu3.4" \
 && test "$(dpkg-query -W -f='${Version}' passwd)" = "1:4.13+dfsg1-4ubuntu3.4" \
 && rm -rf /var/lib/apt/lists/*
RUN groupadd --gid 10001 rag && useradd --uid 10001 --gid 10001 --no-create-home rag \
 && install -d -o rag -g rag -m 0755 /private

FROM python-base AS builder
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /build
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
COPY pyproject.toml uv.lock LICENSE NOTICE ./
COPY rag_core ./rag_core

FROM builder AS core-builder
RUN uv sync --python /usr/bin/python3.12 --frozen --no-dev --no-editable --no-cache \
 && rm -rf /opt/venv/lib/python3.12/site-packages/onnxruntime/datasets \
 && /opt/venv/bin/python -c "import importlib.util, numpy, onnxruntime; assert importlib.util.find_spec('pip') is None; assert 'CPUExecutionProvider' in onnxruntime.get_available_providers()"
FROM builder AS ui-builder
RUN uv sync --python /usr/bin/python3.12 --frozen --no-dev --extra ui --no-editable --no-cache \
 && rm -rf /opt/venv/lib/python3.12/site-packages/onnxruntime/datasets \
 && /opt/venv/bin/python -c "import importlib.util, onnxruntime, pyarrow, streamlit; assert importlib.util.find_spec('pip') is None; assert 'CPUExecutionProvider' in onnxruntime.get_available_providers()"

FROM python-base AS runtime
ARG SOURCE_REVISION=unverified
LABEL org.opencontainers.image.revision=$SOURCE_REVISION
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/opt/venv/bin:$PATH
COPY LICENSE NOTICE /usr/share/doc/rag-core/
USER 10001:10001

FROM runtime AS core
COPY --from=core-builder /opt/venv /opt/venv
ENV RAG_CONFIG=/private/config/config.json HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
WORKDIR /private
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=6s CMD ["/opt/venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=5)"]
ENTRYPOINT ["/opt/venv/bin/rag"]
CMD ["serve", "--host", "0.0.0.0"]

FROM runtime AS ui
COPY --from=ui-builder /opt/venv /opt/venv
COPY app.py /app/app.py
ENV HOME=/tmp
ENTRYPOINT ["/opt/venv/bin/streamlit", "run", "/app/app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.enableCORS=true", "--server.enableXsrfProtection=true", "--browser.gatherUsageStats=false"]

# Preserve docker build . as the Core image, without adding runtime files/layers.
FROM core AS default-core
