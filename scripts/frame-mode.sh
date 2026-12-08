#!/bin/bash
# Turn the slideshow on the Pi's own screen off or on. Run as root (the web app
# uses sudo for exactly these two commands). The web server keeps running either
# way, so phones can still upload photos and change settings.
#   frame-mode.sh stop    close the slideshow and show the login prompt (or desktop)
#   frame-mode.sh start   go back to the slideshow
set -u
DMS="lightdm gdm3 sddm"
has_unit() { systemctl cat "$1.service" >/dev/null 2>&1; }

case "${1:-}" in
  stop)
    systemctl stop photoframe-kiosk.service
    for dm in $DMS; do
      if has_unit "$dm"; then systemctl start "$dm.service"; exit 0; fi
    done
    systemctl start getty@tty1.service
    chvt 1 2>/dev/null || true
    ;;
  start)
    for dm in $DMS; do has_unit "$dm" && systemctl stop "$dm.service"; done
    systemctl stop getty@tty1.service 2>/dev/null || true
    systemctl start photoframe-kiosk.service
    ;;
  *) echo "usage: $0 stop|start"; exit 2 ;;
esac
