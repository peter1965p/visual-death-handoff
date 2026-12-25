# Visual Death Handoff

Eine Seite, einen Text oder eine Datei auf einem anderen Gerät weitermachen – ohne Mail an sich selbst, ohne USB-Stick.

- **Seite senden:** die Adresse öffnet sich auf dem anderen Gerät im Browser (nach Klick auf „Öffnen“ in der Benachrichtigung).
- **Text / Zwischenablage senden:** landet nach „Kopieren“ in der Zwischenablage des anderen Geräts.
- **Datei senden:** wird in `~/Downloads/Handoff` des anderen Geräts abgelegt (nie automatisch ausgeführt oder geöffnet).
- Läuft im Hintergrund als Tray-Symbol; Senden über das Menü des Symbols oder per Kommandozeile:
  `visual-death-handoff senden url https://example.org [--an GERAETEKENNUNG]`, `… senden text "…"`, `… senden datei /pfad/datei`, `… geraete`, `… eingang`.

## So kommt es von Gerät zu Gerät: PlexCloud

Handoff schreibt kleine Nachrichten in einen **Ordner**. Verbinde diesen Ordner in **PlexCloud Desktop** mit einem Cloud-Ordner (z. B. „Handoff“) – auf jedem Gerät. PlexCloud übernimmt die Übertragung (TLS, Rechenzentrum in Frankfurt), Handoff braucht keine eigene Anmeldung und keinen eigenen Server.

- **Kennwort (empfohlen für alles Vertrauliche):** in den Einstellungen auf allen Geräten dasselbe Kennwort eintragen. Dann sind Inhalt, Name des Absenders und Dateien Ende-zu-Ende verschlüsselt (AES-256-GCM, Schlüssel per scrypt aus dem Kennwort). Absender-Kennung, Ziel und Ablaufzeit bleiben lesbar. Ohne Kennwort liegt alles im Klartext im Ordner.
- Nachrichten gelten 24 Stunden; jedes Gerät löscht nur seine eigenen.
- Reichweite heute: Linux und Windows mit PlexCloud Desktop. Für das Handy gibt es noch keine Handoff-App.

## Was Handoff nie tut

Es führt nichts aus: nur `http`/`https`-Adressen werden weitergegeben, Dateien öffnet es nie selbst, Text kommt erst nach „Kopieren“ in die Zwischenablage. Dateinamen werden bereinigt (kein Pfad, keine Punkt-Dateien), unvollständig synchronisierte Dateien werden abgelehnt.

## Installieren

```
sudo sh install.sh              # Programm, Starter, Autostart
sudo sh install.sh --entfernen
```

Oder als Paket `visualdeath-handoff` aus der Visual-Death-Paketquelle. Voraussetzungen: Python 3, PyQt6, `python-cryptography`, `libnotify` (Benachrichtigungen mit Knöpfen).

Beim ersten Start fragt Handoff nach Gerätename, Ordner (Vorgabe `~/Handoff`) und optional dem Kennwort. Einstellungen: `~/.config/visual-death/handoff.json` (nur für den Benutzer lesbar).

## Tests

```
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests
```

Zwei simulierte Geräte über einen gemeinsamen Ordner: Zustellen, Adressieren, Ablauf, halb synchronisierte Dateien, Verschlüsselung (falsches Kennwort, Manipulation), bösartige Adressen, Pfadtricks.

Lizenz: GPL-3.0-or-later.
