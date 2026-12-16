FROM eclipse-temurin:21-jre
WORKDIR /app
COPY --chmod=755 start.sh /start
COPY --chmod=644 control.jar edge.jar ./
USER 10001
ENTRYPOINT ["/start","java","-XX:ActiveProcessorCount=2","-XX:+ExitOnOutOfMemoryError"]
