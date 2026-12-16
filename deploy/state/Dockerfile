FROM postgres:16-alpine
RUN apk add --no-cache haproxy && haproxy -v
USER postgres
ENTRYPOINT ["haproxy","-W","-db","-f","/etc/nexus.cfg"]
