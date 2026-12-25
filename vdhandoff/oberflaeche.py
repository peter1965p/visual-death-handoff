"""Handoff als Tray-Programm: Empfangen im Hintergrund (Benachrichtigung mit „Öffnen“), Senden aus dem Menü oder per Kommandozeile."""
import os
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QDesktopServices, QGuiApplication, QIcon
from PyQt6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QLabel, QLineEdit, QMenu, QMessageBox,
                             QPlainTextEdit, QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget)

from . import VERSION, einstellungen as ein, farben as f, kern, update_ui

STIL = f"""
QWidget {{ background: {f.BG}; color: {f.TEXT}; font-size: 13px; }}
QPushButton {{ background: {f.KOPF}; border: 1px solid {f.RAND}; border-radius: 8px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {f.BLAU}; }}
QLineEdit, QComboBox, QPlainTextEdit {{ background: {f.KOPF}; border: 1px solid {f.RAND}; border-radius: 6px; padding: 5px; }}
QLabel#grau {{ color: {f.GEDAEMPFT}; }}
QMenu {{ background: {f.KOPF}; border: 1px solid {f.RAND}; }} QMenu::item:selected {{ background: {f.BLAU}; }}
"""
SYMBOL = Path(__file__).parent / "assets" / "vdhandoff.svg"


def benachrichtigen(titel: str, text: str, aktionen: dict[str, str], antwort, laufzeit_ms: int = 20000):
    """Systembenachrichtigung mit Knöpfen (notify-send); die Wahl kommt über `antwort(name)`, bei „weggeklickt“ oder ohne notify-send mit ''.
    Läuft im Hintergrund-Thread, stiehlt nie den Tastaturfokus."""
    programm = shutil.which("notify-send")

    def lauf():
        if not programm:
            return antwort("")
        cmd = [programm, "-a", "Visual Death Handoff", "-t", str(laufzeit_ms), "-i", "visual-death-handoff", titel, text]
        for name, beschriftung in aktionen.items():
            cmd[1:1] = ["-A", f"{name}={beschriftung}"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=laufzeit_ms / 1000 + 30)
            antwort(r.stdout.strip())
        except (OSError, subprocess.TimeoutExpired):
            antwort("")
    threading.Thread(target=lauf, daemon=True).start()


class Dienst(QObject):
    """Schaut regelmäßig in den Ordner, meldet neue Nachrichten und hält das eigene Gerät als „zuletzt gesehen“ aktuell."""
    neu = pyqtSignal(object)
    fehler = pyqtSignal(str)
    _antwort = pyqtSignal(object, str)

    def __init__(self, e: ein.Einstellungen, jetzt=datetime.now, gesehen_datei: Path | None = None, intervall_ms: int = 3000):
        super().__init__()
        self.e, self.jetzt, self.gesehen_datei = e, jetzt, gesehen_datei
        self.gesehen = ein.gesehen_laden(gesehen_datei)
        self.eingang: list[kern.Nachricht] = []
        self.letzte_meldung = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.pruefen)
        self.timer.start(intervall_ms)
        self._antwort.connect(self._behandeln)
        self.melden_fehler: set[str] = set()

    def pruefen(self):
        ordner = self.e.ordner_pfad
        if not ordner.is_dir():
            return
        jetzt = self.jetzt()
        if self.letzte_meldung is None or (jetzt - self.letzte_meldung).total_seconds() > 300:
            try:
                kern.geraet_melden(ordner, self.e.geraet_id, self.e.name, jetzt)
                kern.aufraeumen(ordner, self.e.geraet_id, jetzt, self.e.kennwort)
                self.letzte_meldung = jetzt
            except OSError as ex:
                self.fehler.emit(f"Ordner nicht beschreibbar: {ex}")
        gefunden, probleme = kern.neue(ordner, self.e.geraet_id, self.gesehen, jetzt, self.e.kennwort)
        for p in probleme:
            if p not in self.melden_fehler:
                self.melden_fehler.add(p)
                self.fehler.emit(p)
        for n in gefunden:
            self.gesehen.add(n.id)
            self.eingang.append(n)
            ein.gesehen_speichern(self.gesehen, self.gesehen_datei)
            self.neu.emit(n)

    def annehmen(self, n: kern.Nachricht) -> str:
        """Ausführen: Seite im Browser öffnen, Text in die Zwischenablage, Datei in den Eingangsordner holen. Gibt eine kurze Meldung zurück."""
        if n in self.eingang:
            self.eingang.remove(n)
        if n.art == "url":
            QDesktopServices.openUrl(QUrl(kern.url_pruefen(n.inhalt)))
            return "Seite geöffnet."
        if n.art == "text":
            QGuiApplication.clipboard().setText(n.inhalt)
            return "Text liegt in der Zwischenablage."
        ziel = kern.datei_holen(self.e.ordner_pfad, n, Path(self.e.eingang).expanduser(), self.e.kennwort)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(ziel.parent)))
        return f"Datei gespeichert: {ziel}"

    def verwerfen(self, n: kern.Nachricht):
        if n in self.eingang:
            self.eingang.remove(n)

    def _behandeln(self, n, wahl: str):
        if wahl == "annehmen":
            try:
                self.fehler.emit(self.annehmen(n))
            except (kern.HandoffFehler, OSError) as ex:
                self.fehler.emit(str(ex))
        elif wahl == "ablehnen":
            self.verwerfen(n)

    def vorstellen(self, n: kern.Nachricht):
        titel = {"url": "Seite von ", "text": "Text von ", "datei": "Datei von "}[n.art] + (n.von_name or "einem Gerät")
        benachrichtigen(titel, n.kurz(), {"annehmen": "Öffnen" if n.art != "text" else "Kopieren", "ablehnen": "Verwerfen"}, lambda w: self._antwort.emit(n, w))


class SendenDialog(QDialog):
    def __init__(self, eltern, art: str, vorgabe: str, geraete: dict[str, dict], eigene_id: str):
        super().__init__(eltern)
        self.art = art
        self.setWindowTitle({"url": "Seite senden", "text": "Text senden", "datei": "Datei senden"}[art])
        form = QFormLayout(self)
        if art == "text":
            self.feld = QPlainTextEdit(vorgabe)
            self.feld.setMinimumSize(420, 140)
        else:
            self.feld = QLineEdit(vorgabe)
            self.feld.setMinimumWidth(420)
            self.feld.setPlaceholderText("https://…" if art == "url" else "Dateipfad")
        form.addRow("Inhalt" if art != "datei" else "Datei", self.feld)
        self.ziel = QComboBox()
        self.ziel.addItem("Alle anderen Geräte", kern.ALLE)
        for gid, d in geraete.items():
            if gid != eigene_id:
                self.ziel.addItem(d.get("name", gid), gid)
        form.addRow("An", self.ziel)
        knoepfe = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        knoepfe.button(QDialogButtonBox.StandardButton.Ok).setText("Senden")
        knoepfe.accepted.connect(self.accept)
        knoepfe.rejected.connect(self.reject)
        form.addRow(knoepfe)

    def inhalt(self) -> str:
        return self.feld.toPlainText() if self.art == "text" else self.feld.text().strip()

    def an(self) -> str:
        return self.ziel.currentData()


class EinstellungenDialog(QDialog):
    def __init__(self, eltern, e: ein.Einstellungen):
        super().__init__(eltern)
        self.setWindowTitle("Handoff einrichten")
        form = QFormLayout(self)
        self.name = QLineEdit(e.name)
        self.ordner = QLineEdit(e.ordner)
        wahl = QPushButton("Ordner wählen …")
        wahl.clicked.connect(lambda: self.ordner.setText(QFileDialog.getExistingDirectory(self, "Handoff-Ordner", self.ordner.text()) or self.ordner.text()))
        self.kennwort = QLineEdit(e.kennwort)
        self.kennwort.setEchoMode(QLineEdit.EchoMode.Password)
        self.kennwort.setPlaceholderText("leer = nicht verschlüsselt")
        self.eingang = QLineEdit(e.eingang)
        form.addRow("Name dieses Geräts", self.name)
        form.addRow("Ordner", self.ordner)
        form.addRow("", wahl)
        form.addRow("Kennwort (gleich auf allen Geräten)", self.kennwort)
        form.addRow("Empfangene Dateien nach", self.eingang)
        hinweis = QLabel("Verbinde den Ordner in PlexCloud Desktop mit einem Cloud-Ordner (z. B. „Handoff“) – dann erscheint er auf jedem Gerät. "
                         "Mit Kennwort werden Inhalt und Dateien Ende-zu-Ende verschlüsselt (AES-256-GCM); Absender, Ziel und Ablauf bleiben lesbar.")
        hinweis.setWordWrap(True)
        hinweis.setObjectName("grau")
        hinweis.setMaximumWidth(460)
        form.addRow(hinweis)
        knoepfe = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        knoepfe.accepted.connect(self.accept)
        knoepfe.rejected.connect(self.reject)
        form.addRow(knoepfe)

    def uebernehmen(self, e: ein.Einstellungen) -> ein.Einstellungen:
        e.name, e.ordner, e.kennwort, e.eingang = self.name.text().strip() or e.name, self.ordner.text().strip() or e.ordner, self.kennwort.text(), self.eingang.text().strip() or e.eingang
        return e


class Eltern(QWidget):
    """Unsichtbares Elternfenster für Dialoge und für das Selbst-Update (das ein Fenster mit `hinweis` erwartet)."""
    def __init__(self, programm):
        super().__init__()
        self.programm = programm

    def hinweis(self, text: str):
        self.programm.melden(text)


class Programm(QObject):
    def __init__(self, e: ein.Einstellungen):
        super().__init__()
        self.e = e
        self.dienst = Dienst(e)
        self.dienst.neu.connect(self.dienst.vorstellen)
        self.dienst.fehler.connect(self.melden)
        self.fenster = Eltern(self)
        self.tray = QSystemTrayIcon(QIcon(str(SYMBOL)) if SYMBOL.exists() else QIcon.fromTheme("mail-send"))
        self.tray.setToolTip(f"Visual Death Handoff {VERSION}")
        self.menue = QMenu()
        self.tray.setContextMenu(self.menue)
        self.menue.aboutToShow.connect(self.menue_bauen)
        self.menue_bauen()
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
        if not os.environ.get("VDHANDOFF_KEIN_UPDATE"):
            QTimer.singleShot(15000, lambda: update_ui.suchen(self.fenster))

    def melden(self, text: str):
        if self.tray.isVisible():
            self.tray.showMessage("Handoff", text, QSystemTrayIcon.MessageIcon.Information, 5000)

    def menue_bauen(self):
        m = self.menue
        m.clear()
        m.addAction(f"Handoff {VERSION} · {self.e.name}").setEnabled(False)
        m.addSeparator()
        if self.dienst.eingang:
            eingang = m.addMenu(f"Eingang ({len(self.dienst.eingang)})")
            for n in list(self.dienst.eingang):
                a = eingang.addAction(f"{n.von_name or '?'}: {n.kurz()}")
                a.triggered.connect(lambda _=False, n=n: self._eingang_oeffnen(n))
            m.addSeparator()
        for art, text in (("url", "Seite senden …"), ("text", "Text senden …"), ("datei", "Datei senden …")):
            a = m.addAction(text)
            a.triggered.connect(lambda _=False, art=art: self.senden(art))
        m.addAction("Zwischenablage senden").triggered.connect(self.zwischenablage_senden)
        m.addSeparator()
        gm = m.addMenu("Geräte")
        for gid, d in kern.geraete(self.e.ordner_pfad).items():
            gm.addAction(f"{d.get('name', gid)}{' (dieses)' if gid == self.e.geraet_id else ''} · {d.get('zuletzt', '')[:16].replace('T', ' ')}").setEnabled(False)
        if gm.isEmpty():
            gm.addAction("noch keine").setEnabled(False)
        m.addAction("Einstellungen …").triggered.connect(self.einstellungen)
        m.addSeparator()
        m.addAction("Beenden").triggered.connect(QApplication.quit)

    def _eingang_oeffnen(self, n):
        try:
            self.melden(self.dienst.annehmen(n))
        except (kern.HandoffFehler, OSError) as ex:
            QMessageBox.warning(self.fenster, "Handoff", str(ex))

    def senden(self, art: str, vorgabe: str = ""):
        if not self.e.ordner_pfad.is_dir():
            return self.einstellungen()
        if art == "datei" and not vorgabe:
            vorgabe = QFileDialog.getOpenFileName(self.fenster, "Datei senden")[0]
            if not vorgabe:
                return
        if art == "url" and not vorgabe:
            zwischen = QGuiApplication.clipboard().text().strip()
            vorgabe = zwischen if zwischen.startswith(("http://", "https://")) else ""
        d = SendenDialog(self.fenster, art, vorgabe, kern.geraete(self.e.ordner_pfad), self.e.geraet_id)
        d.setStyleSheet(STIL)
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        self._senden(art, d.inhalt(), d.an())

    def _senden(self, art: str, inhalt: str, an: str):
        try:
            kern.senden(self.e.ordner_pfad, self.e.geraet_id, self.e.name, art, inhalt, an, self.e.kennwort, datei=Path(inhalt) if art == "datei" else None)
            self.melden("Gesendet.")
        except (kern.HandoffFehler, OSError) as ex:
            QMessageBox.warning(self.fenster, "Handoff", str(ex))

    def zwischenablage_senden(self):
        text = QGuiApplication.clipboard().text()
        if not text.strip():
            return self.melden("Die Zwischenablage ist leer.")
        self._senden("url" if text.strip().startswith(("http://", "https://")) and "\n" not in text.strip() else "text", text.strip() if text.strip().startswith(("http://", "https://")) and "\n" not in text.strip() else text, kern.ALLE)

    def einstellungen(self):
        d = EinstellungenDialog(self.fenster, self.e)
        d.setStyleSheet(STIL)
        if d.exec() == QDialog.DialogCode.Accepted:
            self.e = d.uebernehmen(self.e)
            ein.speichern(self.e)
            self.dienst.e = self.e
            self.dienst.letzte_meldung = None
            try:
                kern.ordner_vorbereiten(self.e.ordner_pfad)
            except OSError as ex:
                QMessageBox.warning(self.fenster, "Handoff", f"Ordner nicht nutzbar: {ex}")
            self.menue_bauen()


def kommandozeile(args: list[str]) -> int:
    """handoff senden url|text|datei INHALT [--an GERAET] · handoff geraete · handoff eingang"""
    e = ein.laden()
    ordner = e.ordner_pfad
    if not args or args[0] in ("-h", "--help"):
        print(kommandozeile.__doc__)
        return 0
    try:
        if args[0] == "senden" and len(args) >= 3:
            an = args[args.index("--an") + 1] if "--an" in args and args.index("--an") + 1 < len(args) else kern.ALLE
            art, inhalt = args[1], args[2]
            n = kern.senden(ordner, e.geraet_id, e.name, art, inhalt, an, e.kennwort, datei=Path(inhalt) if art == "datei" else None)
            print(n.id)
        elif args[0] == "geraete":
            for gid, d in kern.geraete(ordner).items():
                print(gid, d.get("name", ""), d.get("zuletzt", ""))
        elif args[0] == "eingang":
            gefunden, fehler = kern.neue(ordner, e.geraet_id, set(), datetime.now(), e.kennwort)
            for n in gefunden:
                print(n.id, n.art, n.von_name, n.kurz())
            for x in fehler:
                print("Fehler:", x, file=sys.stderr)
        else:
            print(kommandozeile.__doc__, file=sys.stderr)
            return 2
    except (kern.HandoffFehler, OSError) as ex:
        print(f"Fehler: {ex}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str]) -> int:
    if len(argv) > 1 and argv[1] in ("senden", "geraete", "eingang"):
        return kommandozeile(argv[1:])
    app = QApplication(argv)
    app.setApplicationName("visual-death-handoff")
    app.setDesktopFileName("visual-death-handoff")
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(STIL)
    e = ein.laden()
    erster_start = not ein.KONFIG.exists()
    p = Programm(e)
    if erster_start:
        ein.speichern(e)
        QTimer.singleShot(500, p.einstellungen)
    elif not e.ordner_pfad.is_dir():
        kern.ordner_vorbereiten(e.ordner_pfad)
    if not QSystemTrayIcon.isSystemTrayAvailable():
        QTimer.singleShot(800, lambda: QMessageBox.information(None, "Handoff", "Dein Desktop zeigt keine Tray-Symbole. Handoff läuft trotzdem im Hintergrund und empfängt; senden geht mit „visual-death-handoff senden …“."))
    code = app.exec()
    if getattr(p.fenster, "neustart", False):
        os.execv(sys.executable, [sys.executable, "-m", "vdhandoff", *argv[1:]])
    return code
