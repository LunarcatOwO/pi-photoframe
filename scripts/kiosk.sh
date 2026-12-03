#!/bin/bash
# Started by cage (photoframe-kiosk.service): waits for the server, then opens the
# slideshow fullscreen in Chromium. If Chromium ever exits, systemd restarts it.
URL="${PF_URL:-http://localhost/frame}"
for _ in $(seq 1 90); do
  curl -fs -o /dev/null "${URL%/frame}/api/state" && break
  sleep 1
done
CHROME="$(command -v chromium || command -v chromium-browser)"
exec "$CHROME" \
  --kiosk --start-fullscreen --incognito \
  --ozone-platform=wayland \
  --noerrdialogs --disable-infobars --no-first-run --no-default-browser-check \
  --disable-session-crashed-bubble --disable-features=TranslateUI,Translate,MediaRouter \
  --check-for-update-interval=31536000 --password-store=basic \
  --overscroll-history-navigation=0 --disable-pinch --pull-to-refresh=0 \
  --touch-events=enabled --enable-features=OverlayScrollbar \
  --autoplay-policy=no-user-gesture-required \
  "$URL"
