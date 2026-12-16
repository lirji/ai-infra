FROM postgres:16-alpine
RUN apk add --no-cache python3 py3-pip py3-psycopg2 py3-psutil py3-yaml py3-cryptography && python3 -m venv --system-site-packages /opt/ha && /opt/ha/bin/pip install --no-cache-dir 'patroni[etcd3]==4.1.6' && /opt/ha/bin/patroni --version
ENV PATH="/opt/ha/bin:/usr/local/bin:/usr/bin:/bin"
USER postgres
ENTRYPOINT ["patroni","/etc/patroni.yml"]
