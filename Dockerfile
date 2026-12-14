# Angatlo's web chat in one container, for Render's free plan (ADR 0005). Built and tried in GitHub Actions
# (.github/workflows/container.yml), never on the laptop.
FROM python:3.11-slim

# Playwright's browsers live outside the user's home, so the non-root user can read them.
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src

# An editable install, so every file under src (templates, fonts, static) is read from /app/src as it is in git.
# Only the headless shell is installed: the light browser Playwright starts with no channel (adapters/render.py).
# libatomic1: Playwright's own node driver will not start without it on a slim image.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && pip install -e . \
    && playwright install --with-deps --only-shell chromium \
    && chmod -R a+rX /opt/pw-browsers \
    && rm -rf /var/lib/apt/lists/* /root/.cache

# Not root. The database, its lock and the logs go to ~/.local/share/Angatlo: on the free plan the disk starts empty
# at every start.
RUN useradd --create-home --uid 10001 angatlo
USER angatlo
ENV HOME=/home/angatlo \
    ANGATLO_CHANNEL=web \
    ANGATLO_HOST=0.0.0.0 \
    ANGATLO_BROWSER_CHANNEL=chromium

# Render tells the app its port in PORT (10000 unless set). The helper console stays on 127.0.0.1 inside.
EXPOSE 10000
CMD ["python", "-m", "angatlo.app"]
