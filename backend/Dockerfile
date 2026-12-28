# Stage 1: build the Python packages (needs a compiler and the MySQL client headers)
FROM python:3.13.18-slim-bookworm AS build
RUN apt-get update && apt-get install -y --no-install-recommends gcc pkg-config default-libmysqlclient-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY requirements.txt ./
# --require-hashes: every package (also indirect ones) must match the hash pinned in requirements.txt
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir --require-hashes -r requirements.txt

# Stage 2: runtime, no compiler, no build tools, not root
FROM python:3.13.18-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libmariadb3 fonts-dejavu-core fonts-dejavu-extra \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app
ENV PATH="/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp
COPY --from=build /venv /venv
WORKDIR /app
COPY --chown=root:root manage.py ./
COPY --chown=root:root config ./config
COPY --chown=root:root core ./core
COPY --chown=root:root osticket ./osticket
COPY --chown=root:root api ./api
COPY --chown=root:root locale ./locale
COPY --chown=root:root osticket_plugin ./osticket_plugin
# uploaded plugins; a named volume takes this owner when it is created
RUN install -d -o app -g app /plugins
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status==200 else 1)"
# sets up an empty database when asked to (OST_AUTO_INSTALL=1) and makes the tables osTicket's setup does not (neither
# stops the start when it fails); then the server
CMD ["sh", "-c", "python manage.py install --auto; python manage.py ensure_tables; exec gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 3 --timeout 30 --access-logfile - --access-logformat '%(h)s %(l)s %(u)s %(t)s \"%(m)s %(U)s %(H)s\" %(s)s %(b)s \"-\" \"%(a)s\"'"]
