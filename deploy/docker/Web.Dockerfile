FROM nginx:1.27-alpine
COPY --chmod=644 nginx.conf /etc/nginx/nginx.conf
COPY site/ /app/
RUN find /app/assets -type f \( -name '*.js' -o -name '*.css' \) -exec gzip -9k {} \; && chmod -R a+rX /app
USER 10001
RUN nginx -t
ENTRYPOINT ["nginx","-g","daemon off;"]
