FROM nginx:1.27-alpine
WORKDIR /app
RUN mkdir -p .local/events .local/secondary && chown -R 10001 .local
COPY --chmod=755 gateway /gateway
COPY --chmod=755 start.sh /start
USER 10001
RUN test -x /start && test -x /gateway
ENTRYPOINT ["/start","/gateway"]
