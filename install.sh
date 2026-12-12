#!/bin/bash
# PhotoFrame installer and updater for Raspberry Pi OS (Bookworm or Trixie, Lite or Desktop).
#
# One line on a fresh Pi (needs the GitHub repository to be public):
#   curl -fsSL https://raw.githubusercontent.com/LunarcatOwO/pi-photoframe/main/install.sh | sudo bash
# Or from a downloaded copy:
#   sudo ./install.sh
# Running it again updates to the latest version. Photos and settings are kept.
#
# Optional environment variables:
#   PF_USER=pi              user that runs the frame (default: the user who ran sudo)
#   PF_HOSTNAME=photoframe  rename the Pi so http://photoframe.local works
#                           (default: renames only if it's still called "raspberrypi")
#   WIFI_COUNTRY=US         set the WiFi country if it was never set
#   PF_REPO=<git url>       where to download PhotoFrame from
#   PF_BRANCH=main          which branch to follow
#   PF_NO_REBOOT=1          don't offer to restart at the end
set -euo pipefail

DEST=/opt/photoframe
REPO_DIR="$DEST/src"            # git checkout the updater pulls into
DATA=/var/lib/photoframe
CONF=/etc/photoframe.conf
DEFAULT_REPO=https://github.com/LunarcatOwO/pi-photoframe.git

if [ "$(id -u)" -ne 0 ]; then echo "Please run with sudo:  sudo ./install.sh"; exit 1; fi

# Settings from an earlier install (user, repo, branch), unless overridden.
if [ -f "$CONF" ]; then
  # shellcheck disable=SC1090
  eval "$(grep -E '^(PF_USER|PF_REPO|PF_BRANCH)=' "$CONF" | sed 's/^/SAVED_/')"
fi

# Where this script lives, if it's a real copy of PhotoFrame (not piped from curl).
SRC=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  d="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  [ -f "$d/app/server.py" ] && SRC="$d"
fi

# The updater runs the installer from the git checkout, which stage 1 rewrites. Run a
# temporary copy instead so bash never reads a file that's changing under it.
if [ "${PF_STAGE:-1}" = "1" ] && [ "$SRC" = "$REPO_DIR" ]; then
  TMP="$(mktemp /tmp/photoframe-install.XXXXXX)"; cp "$REPO_DIR/install.sh" "$TMP"
  exec bash "$TMP" "$@"
fi

PF_USER="${PF_USER:-${SAVED_PF_USER:-${SUDO_USER:-}}}"
if [ -z "$PF_USER" ] || [ "$PF_USER" = "root" ]; then
  PF_USER="$(getent passwd 1000 | cut -d: -f1)"
fi
if ! id "$PF_USER" >/dev/null 2>&1; then echo "User '$PF_USER' not found. Set PF_USER=<name>."; exit 1; fi
PF_BRANCH="${PF_BRANCH:-${SAVED_PF_BRANCH:-main}}"
if [ -z "${PF_REPO:-}" ]; then
  PF_REPO="${SAVED_PF_REPO:-}"
  if [ -z "$PF_REPO" ] && [ -n "$SRC" ] && [ "$SRC" != "$REPO_DIR" ]; then
    PF_REPO="$(git -c safe.directory='*' -C "$SRC" config --get remote.origin.url 2>/dev/null || true)"
  fi
  PF_REPO="${PF_REPO:-$DEFAULT_REPO}"
fi

if [ "${PF_STAGE:-1}" = "1" ]; then
  echo "==> Installing PhotoFrame for user '$PF_USER'"
  echo "==> Installing packages (this can take a few minutes the first time)"
  export DEBIAN_FRONTEND=noninteractive
  PKGS="git python3 python3-flask python3-pil python3-qrcode cage network-manager iw curl fonts-dejavu-core avahi-daemon"
  MISSING=""
  for p in $PKGS; do dpkg -s "$p" >/dev/null 2>&1 || MISSING="$MISSING $p"; done
  HAVE_CHROME=1; command -v chromium >/dev/null || command -v chromium-browser >/dev/null || HAVE_CHROME=0
  if [ -n "$MISSING" ] || [ "$HAVE_CHROME" = 0 ]; then
    apt-get update
    [ -n "$MISSING" ] && apt-get install -y --no-install-recommends $MISSING
    if [ "$HAVE_CHROME" = 0 ]; then apt-get install -y chromium || apt-get install -y chromium-browser; fi
    apt-get install -y python3-pillow-heif 2>/dev/null || true   # HEIC support where available
  fi

  echo "==> Downloading the latest PhotoFrame ($PF_BRANCH)"
  mkdir -p "$DEST"
  export GIT_TERMINAL_PROMPT=0
  GOT=0
  if [ -d "$REPO_DIR/.git" ]; then
    git -C "$REPO_DIR" remote set-url origin "$PF_REPO"
    if git -C "$REPO_DIR" fetch --depth 1 origin "$PF_BRANCH"; then
      git -C "$REPO_DIR" reset --hard FETCH_HEAD && git -C "$REPO_DIR" clean -fdq && GOT=1
    fi
  else
    rm -rf "$REPO_DIR.new"
    if git clone --depth 1 --branch "$PF_BRANCH" "$PF_REPO" "$REPO_DIR.new"; then
      rm -rf "$REPO_DIR"; mv "$REPO_DIR.new" "$REPO_DIR"; GOT=1
    fi
  fi
  if [ "$GOT" = 0 ]; then
    if [ -n "$SRC" ]; then
      echo "    Couldn't download from $PF_REPO (is the repository private?)."
      echo "    Installing from $SRC instead. The in-app updater needs the download to work."
      rm -rf "$REPO_DIR"; mkdir -p "$REPO_DIR"
      cp -r "$SRC/." "$REPO_DIR/"
    elif [ -f "$REPO_DIR/app/server.py" ]; then
      echo "    Couldn't reach $PF_REPO. Reinstalling the version already on this Pi."
    else
      echo "Couldn't download PhotoFrame from $PF_REPO."
      echo "Check the Pi is online. If the repository is private, make it public, or clone it"
      echo "yourself and run:  sudo ./install.sh"
      exit 1
    fi
  fi
  chown -R root:root "$REPO_DIR"
  # Carry on with the freshly downloaded installer, so updates can change install steps too.
  PF_STAGE=2 PF_USER="$PF_USER" PF_REPO="$PF_REPO" PF_BRANCH="$PF_BRANCH" exec bash "$REPO_DIR/install.sh" </dev/null
fi

SRC="$REPO_DIR"
UPDATING=0; systemctl is-enabled photoframe.service >/dev/null 2>&1 && UPDATING=1

printf 'PF_USER=%s\nPF_REPO=%s\nPF_BRANCH=%s\n' "$PF_USER" "$PF_REPO" "$PF_BRANCH" > "$CONF"

echo "==> Copying files to $DEST"
mkdir -p "$DEST"
rm -rf "$DEST/app.new" && cp -r "$SRC/app" "$DEST/app.new" && rm -rf "$DEST/app" && mv "$DEST/app.new" "$DEST/app"
rm -rf "$DEST/scripts" && cp -r "$SRC/scripts" "$DEST/scripts"
chown -R root:root "$DEST/app" "$DEST/scripts"
ln -sf "$DEST/scripts/photoframe" /usr/local/bin/photoframe   # photoframe start|stop|status|update|logs
chmod +x "$DEST/scripts/"*.sh
rm -rf "$DEST/cursors" && python3 "$DEST/scripts/blank-cursor.py" "$DEST/cursors"   # hides the mouse pointer on the frame
mkdir -p "$DATA"
chown -R "$PF_USER:$PF_USER" "$DATA"
usermod -aG video,render,input "$PF_USER" 2>/dev/null || usermod -aG video "$PF_USER"

echo "==> Installing services"
for unit in photoframe.service photoframe-kiosk.service photoframe-update.service; do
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
$PF_USER ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff, /usr/bin/systemctl restart photoframe-kiosk.service, /usr/bin/systemctl start --no-block photoframe-update.service, $DEST/scripts/frame-mode.sh stop, $DEST/scripts/frame-mode.sh start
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

VERSION="$(git -C "$SRC" log -1 --format='%cd (%h)' --date=format:'%Y-%m-%d' 2>/dev/null || echo unknown)"
if [ "$UPDATING" = 1 ]; then
  # Already set up: show the new version on the screen straight away.
  systemctl restart photoframe-kiosk.service 2>/dev/null || true
  echo
  echo "Updated to $VERSION. Photos and settings were kept."
  exit 0
fi

echo
echo "All done! Installed version $VERSION."
echo "The photo frame starts by itself every time the Pi turns on."
echo "Upload photos from a phone at http://$(hostname).local/ (the frame also shows a code to scan)."
echo
if [ -z "${PF_NO_REBOOT:-}" ] && [ -r /dev/tty ] && { : </dev/tty; } 2>/dev/null; then
  read -r -p "Restart now to start the photo frame? [Y/n] " answer </dev/tty || answer=n
  case "$answer" in
    n|N|no|No) echo "OK. Run 'sudo reboot' when you're ready." ;;
    *) echo "Restarting..."; reboot ;;
  esac
else
  echo "Run 'sudo reboot' to start the photo frame."
fi
