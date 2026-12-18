FROM python:3.12-slim
WORKDIR /srv
# EXTRAS=transcribe adds speech-to-text (about 150 MB of libraries; the models are fetched on first
# use into /models, or at build time with PRELOAD_MODEL=whisper-turbo). See docs/transcription.md.
ARG EXTRAS=""
ARG PRELOAD_MODEL=""
ENV TRANSCRIBE_MODEL_DIR=/models
# Search by meaning's built-in model, bge-small-en-v1.5 (about 70 MB of libraries and a 67 MB model, fetched at
# build time into /models/meaning). MEANING=false leaves it out; search by meaning can then still use a
# workspace's own AI key. See docs/search-by-meaning.md.
ARG MEANING=true
ENV MEANING_MODEL_DIR=/models/meaning
# pg_dump and age for the nightly encrypted off-site copy (docs/backups.md). pg_dump refuses to dump a server
# newer than itself, so the client comes from the PostgreSQL project's own apt repository at PG_CLIENT (18,
# which also dumps older servers) instead of Debian's older default. fonts-nanum (about 34 MB) lets PDF reports
# draw Korean; other CJK languages need fonts-noto-cjk (docs/reports.md).
ARG PG_CLIENT=18
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" \
       > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-${PG_CLIENT} age fonts-nanum \
    && apt-get purge -y curl && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml ./
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./
COPY examples ./examples
RUN ALL="$EXTRAS"; if [ "$MEANING" = "true" ]; then ALL="${ALL:+$ALL,}meaning"; fi; \
    pip install --no-cache-dir ".${ALL:+[$ALL]}"
RUN if [ "$MEANING" = "true" ]; then vaundro meaning download || echo "The search model is fetched on first use instead."; fi
RUN if [ -n "$PRELOAD_MODEL" ]; then TRANSCRIBE_MODEL=$PRELOAD_MODEL vaundro transcribe download; fi
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
