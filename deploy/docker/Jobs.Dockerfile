FROM postgres:16-alpine AS client
RUN mkdir /libs && ldd /usr/local/bin/psql | awk '/=> \/(usr\/)?(local\/)?lib\// && !/musl/{print $3}' | xargs -I{} cp -L {} /libs/
FROM python:3.12-alpine
COPY --from=client /usr/local/bin/psql /usr/local/bin/psql
COPY --from=client /libs/ /usr/local/lib/
WORKDIR /app
COPY --chmod=644 scripts/ scripts/
COPY --chmod=644 tests/ tests/
COPY --chmod=755 start.sh /start
RUN chmod 755 scripts tests && mkdir .local && chown 10001 .local && psql --version
USER 10001
RUN test -r tests/quality_gate.py && test -r scripts/billing.py
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENTRYPOINT ["/start","python3"]
