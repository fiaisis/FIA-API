# Python 3.12 slim on Debian Trixie
FROM python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS base

FROM base AS build
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev libpq-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY pyproject.toml README.md ./
COPY fia_api ./fia_api
RUN python -m venv --without-pip /opt/venv \
    && python -m pip --python /opt/venv install --no-cache-dir .

FROM base
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends libpq5 \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes pip

ENV PATH="/opt/venv/bin:${PATH}"
WORKDIR /fia_api
COPY --from=build /opt/venv /opt/venv
COPY fia_api ./fia_api

EXPOSE 80
CMD ["opentelemetry-instrument", "uvicorn", "fia_api.fia_api:app", "--host", "0.0.0.0", "--port", "80"]
