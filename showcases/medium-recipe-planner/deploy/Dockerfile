# Household recipe planner (FastAPI + SQLite single page app)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# A non-root user owns the code and the SQLite data folder.
RUN groupadd --system --gid 1001 app \
    && useradd --system --uid 1001 --gid app --create-home --home-dir /home/app app \
    && mkdir -p /app /data \
    && chown -R app:app /app /data

WORKDIR /app

# Dependencies first, so this layer is reused when only src/ changes.
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# The modules import each other by file name, so the folder is on PYTHONPATH.
COPY src/ /app/src/
RUN chown -R app:app /app

ENV PYTHONPATH=/app/src \
    RECIPE_DB_PATH=/data/planner.db

USER app

VOLUME ["/data"]

EXPOSE 8000

# main.py exposes create_app(); uvicorn builds the app with --factory
# and listens on all interfaces inside the container.
CMD ["uvicorn", "main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
