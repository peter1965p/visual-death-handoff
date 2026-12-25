#!/bin/sh
# Installiert Handoff systemweit (als root): Programm nach /usr/lib/visual-death-handoff, Starter, Autostart beim Anmelden.
#   sudo sh install.sh              installieren
#   sudo sh install.sh --entfernen  entfernen (Einstellungen und der Handoff-Ordner bleiben)
set -eu
[ "$(id -u)" -eq 0 ] || { echo "Bitte mit sudo starten." >&2; exit 1; }
HIER=$(cd "$(dirname "$0")" && pwd)
if [ "${1:-}" = "--entfernen" ]; then
  rm -rf /usr/lib/visual-death-handoff /usr/bin/visual-death-handoff /etc/xdg/autostart/visual-death-handoff.desktop \
         /usr/share/applications/visual-death-handoff.desktop /usr/share/icons/hicolor/scalable/apps/visual-death-handoff.svg
  echo "Entfernt."
  exit 0
fi
rm -rf /usr/lib/visual-death-handoff/vdhandoff
install -d /usr/lib/visual-death-handoff
cp -r "$HIER/vdhandoff" /usr/lib/visual-death-handoff/
find /usr/lib/visual-death-handoff -name __pycache__ -prune -exec rm -rf {} +
install -Dm755 "$HIER/system/visual-death-handoff" /usr/bin/visual-death-handoff
install -Dm644 "$HIER/system/visual-death-handoff-autostart.desktop" /etc/xdg/autostart/visual-death-handoff.desktop
install -Dm644 "$HIER/visual-death-handoff.desktop" /usr/share/applications/visual-death-handoff.desktop
install -Dm644 "$HIER/vdhandoff/assets/vdhandoff.svg" /usr/share/icons/hicolor/scalable/apps/visual-death-handoff.svg
gtk-update-icon-cache -q /usr/share/icons/hicolor 2>/dev/null || true
echo "Fertig. Startet ab der nächsten Anmeldung von selbst; jetzt starten: visual-death-handoff"
