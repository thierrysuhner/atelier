# Build the whole application server from the project root context.
FROM python:3.12-slim

# Python settings: unbuffered logs and the folder that holds the modules, which
# import each other by file name.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# Install the dependencies first, so this layer is reused when only src/ changes.
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# Then copy the program itself.
COPY src /app/src

# The program keeps its data in "data/" and its backups in "backups/", relative to
# the working directory. Both folders are named volumes owned by the non-root user.
RUN useradd --create-home --uid 1000 club \
    && mkdir -p /app/data /app/backups \
    && chown -R club:club /app

USER club

# The web server listens on all interfaces inside the container on its fixed port.
EXPOSE 8000

ENTRYPOINT ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
