#!/bin/bash
# Run by photoframe-update.service (as root) when someone taps "Update" in Settings.
# Downloads the latest PhotoFrame and reinstalls it. Output goes to update.log,
# and the result to update-result.json, which the settings page reads.
DATA=/var/lib/photoframe
RESULT="$DATA/update-result.json"
echo "Started $(date)"
if PF_NO_REBOOT=1 bash /opt/photoframe/src/install.sh; then
  ok=true; msg="Updated"
else
  ok=false; msg="$(tail -n 3 "$DATA/update.log" 2>/dev/null | tr '\n"\\' '   ' | cut -c1-300)"
fi
printf '{"ok": %s, "time": %s, "message": "%s"}\n' "$ok" "$(date +%s)" "$msg" > "$RESULT.tmp"
mv "$RESULT.tmp" "$RESULT"
$ok
