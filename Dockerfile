FROM python:3.12-slim
WORKDIR /srv
# EXTRAS=transcribe adds speech-to-text (about 150 MB of libraries; the models are fetched on first
# use into /models, or at build time with PRELOAD_MODEL=whisper-turbo). See docs/transcription.md.
ARG EXTRAS=""
ARG PRELOAD_MODEL=""
ENV TRANSCRIBE_MODEL_DIR=/models
# pg_dump and age for the nightly encrypted off-site copy (docs/backups.md). fonts-nanum (about 34 MB) lets
# PDF reports draw Korean; other CJK languages need fonts-noto-cjk (docs/reports.md).
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client age fonts-nanum \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml ./
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./
COPY examples ./examples
RUN pip install --no-cache-dir ".${EXTRAS:+[$EXTRAS]}"
RUN if [ -n "$PRELOAD_MODEL" ]; then TRANSCRIBE_MODEL=$PRELOAD_MODEL vaundro transcribe download; fi
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
