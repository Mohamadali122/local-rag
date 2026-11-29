# Only component with a route outside the internal network. Forwards exactly two fixed ports:
#   host 127.0.0.1:8765 -> rag:8000 (UI/API)      rag -> host.docker.internal:1234 (LM Studio on Windows loopback)
# Pinned by digest (alpine:3.20, 2026-11-24).
FROM alpine:3.20@sha256:d9e853e87e55526f6b2917df91a2115c36dd7c696a35be12163d44e6e2a4b6bc
RUN apk add --no-cache socat && adduser -D -u 10002 gw
USER 10002
CMD ["sh", "-c", "socat TCP-LISTEN:8765,fork,reuseaddr TCP:rag:8000 & socat TCP-LISTEN:1234,fork,reuseaddr TCP:host.docker.internal:1234 & wait"]
