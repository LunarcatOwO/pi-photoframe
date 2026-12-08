#!/bin/bash
# Removes PhotoFrame services and config. Photos in /var/lib/photoframe are kept
# unless you pass --purge.
set -e
if [ "$(id -u)" -ne 0 ]; then echo "Please run with sudo"; exit 1; fi
systemctl disable --now photoframe-kiosk.service photoframe.service 2>/dev/null || true
nmcli con delete PhotoFrame-Hotspot 2>/dev/null || true
rm -f /etc/systemd/system/photoframe.service /etc/systemd/system/photoframe-kiosk.service \
      /etc/polkit-1/rules.d/50-photoframe.rules /etc/udev/rules.d/99-photoframe-backlight.rules \
      /etc/systemd/system/photoframe-update.service /etc/photoframe.conf \
      /etc/sudoers.d/photoframe /etc/NetworkManager/dnsmasq-shared.d/photoframe-captive.conf
rm -rf /opt/photoframe /usr/local/bin/photoframe
[ "${1:-}" = "--purge" ] && rm -rf /var/lib/photoframe
systemctl enable getty@tty1.service 2>/dev/null || true
systemctl daemon-reload
echo "PhotoFrame removed. To get the desktop back (if you had one): sudo systemctl set-default graphical.target && sudo reboot"
