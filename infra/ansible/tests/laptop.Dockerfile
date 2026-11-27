FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN echo 'Acquire::http::Timeout "15"; Acquire::https::Timeout "15"; Acquire::Retries "2";' > /etc/apt/apt.conf.d/99timeouts
RUN apt-get update \
    && apt-get install -y --no-install-recommends systemd systemd-sysv python3 python3-apt sudo ca-certificates iproute2 \
    && systemctl mask systemd-resolved.service getty.target console-getty.service
ADD --checksum=sha256:3e03dacf222698c60b8e2f990b809ca1b3e104de127767864284e6c228f1fb39 \
    https://pkgs.tailscale.com/stable/ubuntu/noble.noarmor.gpg /usr/share/keyrings/tailscale-archive-keyring.gpg
RUN chmod 644 /usr/share/keyrings/tailscale-archive-keyring.gpg \
    && echo "deb [signed-by=/usr/share/keyrings/tailscale-archive-keyring.gpg] https://pkgs.tailscale.com/stable/ubuntu noble main" \
       > /etc/apt/sources.list.d/tailscale.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends tailscale \
    && echo TS_NO_LOGS_NO_SUPPORT=true >> /etc/default/tailscaled
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
