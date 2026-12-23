FROM debian:bookworm-slim
RUN apt-get update -qq && apt-get install -y --no-install-recommends \
    python3 iproute2 nftables dnsmasq-base iputils-ping dnsutils wireguard-tools \
    procps ca-certificates netbase && rm -rf /var/lib/apt/lists/*
WORKDIR /work
ENV PYTHONDONTWRITEBYTECODE=1
USER 65534:65534
CMD ["python3", "lab/integration.py"]
