FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends systemd systemd-sysv udev modemmanager ethtool ansible-core python3 git \
    && rm -rf /var/lib/apt/lists/*
COPY modemmanager-in-container.conf /etc/systemd/system/ModemManager.service.d/container.conf
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
