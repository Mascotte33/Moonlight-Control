FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      systemd systemd-sysv dbus python3 python3-apt sudo \
      lightdm dconf-cli libglib2.0-bin cinnamon-desktop-data cinnamon-settings-daemon \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --shell /bin/bash moonlight \
 && mkdir -p /usr/share/xsessions \
 && printf '[Desktop Entry]\nName=Cinnamon\nExec=cinnamon-session-cinnamon\nType=Application\n' \
      > /usr/share/xsessions/cinnamon.desktop \
 && printf '[Seat:*]\nautologin-user=someone-else\nuser-session=cinnamon-wayland\n' \
      > /etc/lightdm/lightdm.conf
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
