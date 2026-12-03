#!/bin/bash
# PhotoFrame installer for Raspberry Pi OS (Bookworm or Trixie, Lite or Desktop).
#   sudo ./install.sh
# Optional environment variables:
#   PF_USER=pi              user that runs the frame (default: the user who ran sudo)
#   PF_HOSTNAME=photoframe  rename the Pi so http://photoframe.local works
#                           (default: renames only if it's still called "raspberrypi")
#   WIFI_COUNTRY=US         set the WiFi country if it was never set
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST=/opt/photoframe
DATA=/var/lib/photoframe

if [ "$(id -u)" -ne 0 ]; then echo "Please run with sudo:  sudo ./install.sh"; exit 1; fi
PF_USER="${PF_USER:-${SUDO_USER:-}}"
if [ -z "$PF_USER" ] || [ "$PF_USER" = "root" ]; then
  PF_USER="$(getent passwd 1000 | cut -d: -f1)"
fi
if ! id "$PF_USER" >/dev/null 2>&1; then echo "User '$PF_USER' not found. Set PF_USER=<name>."; exit 1; fi
echo "==> Installing PhotoFrame for user '$PF_USER'"

echo "==> Installing packages (this can take a few minutes)"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  python3 python3-flask python3-pil python3-qrcode \
  cage network-manager iw curl fonts-dejavu-core avahi-daemon
if ! command -v chromium >/dev/null && ! command -v chromium-browser >/dev/null; then
  apt-get install -y chromium || apt-get install -y chromium-browser
fi
apt-get install -y python3-pillow-heif 2>/dev/null || true   # HEIC support where available

echo "==> Copying files to $DEST"
mkdir -p "$DEST"
cp -r "$SRC/app" "$SRC/scripts" "$DEST/"
chmod +x "$DEST/scripts/"*.sh
mkdir -p "$DATA"
chown -R "$PF_USER:$PF_USER" "$DATA"
usermod -aG video,render,input "$PF_USER" 2>/dev/null || usermod -aG video "$PF_USER"

echo "==> Installing services"
for unit in photoframe.service photoframe-kiosk.service; do
  sed "s/__USER__/$PF_USER/g" "$SRC/systemd/$unit" > "/etc/systemd/system/$unit"
done

echo "==> Permissions for WiFi, brightness and power buttons"
mkdir -p /etc/polkit-1/rules.d
sed "s/__USER__/$PF_USER/g" "$SRC/config/polkit-photoframe.rules" > /etc/polkit-1/rules.d/50-photoframe.rules
cp "$SRC/config/99-photoframe-backlight.rules" /etc/udev/rules.d/
for d in /sys/class/backlight/*; do
  [ -e "$d/brightness" ] || continue
  chgrp video "$d/brightness" "$d/bl_power" 2>/dev/null || true
  chmod g+w "$d/brightness" "$d/bl_power" 2>/dev/null || true
done
cat > /etc/sudoers.d/photoframe <<EOF
$PF_USER ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff, /usr/bin/systemctl restart photoframe-kiosk.service
EOF
chmod 440 /etc/sudoers.d/photoframe
visudo -cf /etc/sudoers.d/photoframe >/dev/null

echo "==> Setup hotspot captive portal"
mkdir -p /etc/NetworkManager/dnsmasq-shared.d
cp "$SRC/config/dnsmasq-captive.conf" /etc/NetworkManager/dnsmasq-shared.d/photoframe-captive.conf

echo "==> WiFi"
systemctl enable --now NetworkManager >/dev/null 2>&1 || true
if [ -n "${WIFI_COUNTRY:-}" ] && command -v raspi-config >/dev/null; then
  raspi-config nonint do_wifi_country "$WIFI_COUNTRY" || true
fi
rfkill unblock wifi 2>/dev/null || true

CUR_HOST="$(hostname)"
NEW_HOST="${PF_HOSTNAME:-}"
if [ -z "$NEW_HOST" ] && [ "$CUR_HOST" = "raspberrypi" ]; then NEW_HOST=photoframe; fi
if [ -n "$NEW_HOST" ] && [ "$NEW_HOST" != "$CUR_HOST" ]; then
  echo "==> Renaming this Pi to '$NEW_HOST' (http://$NEW_HOST.local)"
  hostnamectl set-hostname "$NEW_HOST"
  sed -i "s/127.0.1.1.*/127.0.1.1\t$NEW_HOST/" /etc/hosts
fi

echo "==> Boot straight into the frame"
# The frame replaces the desktop (if any) and the tty1 login prompt.
systemctl set-default multi-user.target
for dm in lightdm gdm3 sddm; do systemctl disable "$dm" >/dev/null 2>&1 || true; done
systemctl disable getty@tty1.service >/dev/null 2>&1 || true
# keep boot text quiet and stop the console blanking the screen
CMDLINE=/boot/firmware/cmdline.txt; [ -f "$CMDLINE" ] || CMDLINE=/boot/cmdline.txt
if [ -f "$CMDLINE" ]; then
  grep -q "consoleblank=0" "$CMDLINE" || sed -i '1 s/$/ consoleblank=0/' "$CMDLINE"
  grep -q "logo.nologo" "$CMDLINE" || sed -i '1 s/$/ logo.nologo quiet loglevel=3/' "$CMDLINE"
fi

udevadm control --reload-rules 2>/dev/null || true
systemctl daemon-reload
systemctl enable photoframe.service photoframe-kiosk.service
systemctl restart polkit 2>/dev/null || true
systemctl restart photoframe.service

echo
echo "All done! The photo frame starts by itself every time the Pi turns on."
echo "Upload photos from a phone at http://$(hostname).local/ (the frame also shows a code to scan)."
echo
if [ -t 0 ] && [ -z "${PF_NO_REBOOT:-}" ]; then
  read -r -p "Restart now to start the photo frame? [Y/n] " answer || answer=n
  case "$answer" in
    n|N|no|No) echo "OK. Run 'sudo reboot' when you're ready." ;;
    *) echo "Restarting..."; reboot ;;
  esac
else
  echo "Run 'sudo reboot' to start the photo frame."
fi
