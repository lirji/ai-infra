FROM python:3.12-alpine
RUN pip install --no-cache-dir 'nats-py==2.12.0' 'psycopg[binary]==3.2.13'
WORKDIR /app
USER 10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --chmod=444 bridge.py bus_receipts.py /app/
ENTRYPOINT ["python3","bridge.py"]
