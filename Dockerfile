# xHarness node image: the web UI and API on :3080, run as a non-root user.
FROM python:3.12.16-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# The same UID as the host account that owns the bind-mounted data and secret files,
# so they can stay 0600 on the host and still be readable here.
ARG UID=1000
ARG GID=1000

# git: the agent's worktree isolation and the shared task board call it.
# openssh-client: conversations may work on other machines over SSH.
# poppler-utils: the read tool turns uploaded PDFs into text with pdftotext.
# libreoffice, fonts-noto-cjk: converting Office files and working out formulas (office.py).
RUN apt-get update \
 && apt-get install -y --no-install-recommends git openssh-client poppler-utils \
    libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid "$GID" xharness \
 && useradd --uid "$UID" --gid "$GID" --create-home --shell /bin/bash xharness \
 && install -d -o xharness -g xharness -m 0700 /data /work

WORKDIR /opt/xharness
COPY pyproject.toml README.md LICENSE ./
COPY xharness ./xharness
RUN pip install --no-cache-dir --root-user-action=ignore ".[secure]"

ENV XHARNESS_HOME=/data \
    XHARNESS_CONTAINER=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER xharness
WORKDIR /work
EXPOSE 3080
# umask 077: sessions, audit logs and uploads land on the host 0600, not readable by other host accounts.
ENTRYPOINT ["sh", "-c", "umask 077 && exec xharness \"$@\"", "xharness"]
CMD ["web", "--host", "0.0.0.0", "--port", "3080", "--no-open"]
