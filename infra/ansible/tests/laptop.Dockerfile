FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN echo 'Acquire::http::Timeout "15"; Acquire::https::Timeout "15"; Acquire::Retries "2";' > /etc/apt/apt.conf.d/99timeouts
RUN apt-get -o Acquire::Retries=10 update \
    && apt-get -o Acquire::Retries=10 install -y --no-install-recommends systemd systemd-sysv python3 python3-apt sudo ca-certificates iproute2 iptables \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* /etc/apt/sources.list.d/ubuntu.sources \
    && systemctl mask systemd-resolved.service getty.target console-getty.service
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
