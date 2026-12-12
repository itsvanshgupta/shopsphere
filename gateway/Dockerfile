# Build from the repository root: docker build -f gateway/Dockerfile .
FROM nginx:1.31-alpine
# Pull in security fixes released after the base image was built.
RUN apk upgrade --no-cache

COPY gateway/nginx.conf /etc/nginx/nginx.conf
# Optional env vars (API_RATE, LOGIN_RATE, AI_RATE) override the rate limits at start-up.
COPY --chmod=0755 gateway/30-rate-limits.sh /docker-entrypoint.d/30-rate-limits.sh
COPY frontend/ /usr/share/nginx/html/

EXPOSE 80
