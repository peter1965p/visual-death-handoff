import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["VDHANDOFF_KEIN_UPDATE"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PyQt6.QtGui import QGuiApplication  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from vdhandoff import einstellungen as ein, kern, oberflaeche  # noqa: E402

app = QApplication.instance() or QApplication([])
JETZT = datetime(2026, 12, 25, 15, 0, 0)


class Dienst(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        w = Path(self.t.name)
        self.o = w / "Handoff"
        self.a = ein.Einstellungen("aaaaaaaaaaaa", "Kleiner", str(self.o), "", str(w / "A-Eingang"))
        self.b = ein.Einstellungen("bbbbbbbbbbbb", "Laptop", str(self.o), "", str(w / "B-Eingang"))
        self.dienst_b = oberflaeche.Dienst(self.b, jetzt=lambda: JETZT, gesehen_datei=w / "gesehen-b.json", intervall_ms=10 ** 7)

    def tearDown(self):
        self.dienst_b.timer.stop()
        self.t.cleanup()

    def test_neue_nachricht_wird_gemeldet_nur_einmal_und_ueberlebt_neustart(self):
        kern.ordner_vorbereiten(self.o)
        gemeldet = []
        self.dienst_b.neu.connect(gemeldet.append)
        n = kern.senden(self.o, self.a.geraet_id, "Kleiner", "url", "https://example.org", jetzt=JETZT)
        self.dienst_b.pruefen()
        self.dienst_b.pruefen()
        self.assertEqual([x.id for x in gemeldet], [n.id])
        self.assertEqual([x.id for x in self.dienst_b.eingang], [n.id])
        neu = oberflaeche.Dienst(self.b, jetzt=lambda: JETZT, gesehen_datei=Path(self.t.name) / "gesehen-b.json", intervall_ms=10 ** 7)
        weitere = []
        neu.neu.connect(weitere.append)
        neu.pruefen()
        neu.timer.stop()
        self.assertEqual(weitere, [])                                  # nach Neustart nicht noch einmal
        self.assertTrue((self.o / "geraete" / "bbbbbbbbbbbb.json").exists())

    def test_annehmen_url_text_datei(self):
        kern.ordner_vorbereiten(self.o)
        quelle = Path(self.t.name) / "x.txt"
        quelle.write_text("inhalt")
        kern.senden(self.o, self.a.geraet_id, "Kleiner", "url", "https://example.org/a", jetzt=JETZT)
        kern.senden(self.o, self.a.geraet_id, "Kleiner", "text", "Hallo vom Kleinen", jetzt=JETZT + timedelta(seconds=1))
        kern.senden(self.o, self.a.geraet_id, "Kleiner", "datei", "", datei=quelle, jetzt=JETZT + timedelta(seconds=2))
        self.dienst_b.pruefen()
        url, text, datei = self.dienst_b.eingang
        geoeffnet = []
        with mock.patch.object(oberflaeche.QDesktopServices, "openUrl", lambda u: geoeffnet.append(u.toString()) or True):
            self.assertEqual(self.dienst_b.annehmen(url), "Seite geöffnet.")
            self.assertIn("Datei gespeichert", self.dienst_b.annehmen(datei))
        self.assertEqual(geoeffnet[0], "https://example.org/a")
        self.assertTrue(geoeffnet[1].startswith("file://"))                 # Ordner gezeigt, Datei nie selbst ausgeführt
        self.dienst_b.annehmen(text)
        self.assertEqual(QGuiApplication.clipboard().text(), "Hallo vom Kleinen")
        self.assertEqual((Path(self.b.eingang) / "x.txt").read_text(), "inhalt")
        self.assertEqual(self.dienst_b.eingang, [])

    def test_boese_adresse_wird_nie_geoeffnet(self):
        kern.ordner_vorbereiten(self.o)
        n = kern.Nachricht("d" * 32, "aaaaaaaaaaaa", "X", "*", "url", "javascript:alert(1)", "2026-12-25T15:00:00", "2026-12-26T15:00:00")
        with mock.patch.object(oberflaeche.QDesktopServices, "openUrl") as offen:
            with self.assertRaises(kern.HandoffFehler):
                self.dienst_b.annehmen(n)
            offen.assert_not_called()

    def test_verschluesselt_mit_kennwort_auf_beiden_seiten(self):
        self.b.kennwort = "gemeinsam"
        self.dienst_b.e = self.b
        kern.senden(self.o, self.a.geraet_id, "Kleiner", "text", "streng geheim", kennwort="gemeinsam", jetzt=JETZT)
        self.dienst_b.pruefen()
        self.assertEqual(self.dienst_b.eingang[0].inhalt, "streng geheim")

    def test_fehler_ohne_ordner_ist_kein_absturz(self):
        self.dienst_b.pruefen()                                         # Ordner gibt es noch nicht: nichts passiert
        self.assertEqual(self.dienst_b.eingang, [])


class Einstellungen(unittest.TestCase):
    def test_speichern_laden_nur_fuer_den_benutzer_lesbar(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "k" / "handoff.json"
            e = ein.Einstellungen("aaaaaaaaaaaa", "Kleiner", "/x/Handoff", "geheim", "/x/E")
            ein.speichern(e, d)
            self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o600)
            self.assertEqual(ein.laden(d), e)

    def test_kaputte_datei_gibt_vernuenftige_vorgaben(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "h.json"
            d.write_text("{kaputt")
            e = ein.laden(d)
            self.assertTrue(kern.GERAET_MUSTER.match(e.geraet_id))
            d.write_text('{"geraet_id": "../..", "name": "X"}')
            self.assertTrue(kern.GERAET_MUSTER.match(ein.laden(d).geraet_id))


class Kommandozeile(unittest.TestCase):
    def test_senden_geraete_eingang(self):
        with tempfile.TemporaryDirectory() as t:
            w = Path(t)
            ein_a = ein.Einstellungen("aaaaaaaaaaaa", "Kleiner", str(w / "H"))
            ein.speichern(ein_a, w / "a.json")
            with mock.patch.object(ein, "KONFIG", w / "a.json"):
                self.assertEqual(oberflaeche.kommandozeile(["senden", "url", "https://example.org"]), 0)
                self.assertEqual(oberflaeche.kommandozeile(["senden", "url", "javascript:1"]), 1)
                self.assertEqual(oberflaeche.kommandozeile(["senden", "befehl", "x"]), 1)
            self.assertEqual(len(list((w / "H" / "nachrichten").glob("*.json"))), 1)


class Fenster(unittest.TestCase):
    def test_menue_und_dialoge_rendern(self):
        with tempfile.TemporaryDirectory() as t:
            w = Path(t)
            e = ein.Einstellungen("aaaaaaaaaaaa", "Kleiner", str(w / "H"), "", str(w / "E"))
            p = oberflaeche.Programm(e)
            kern.geraet_melden(w / "H", "bbbbbbbbbbbb", "Laptop", JETZT)
            p.menue_bauen()
            texte = [a.text() for a in p.menue.actions()]
            self.assertTrue(any("Seite senden" in x for x in texte) and any("Einstellungen" in x for x in texte))
            d = oberflaeche.SendenDialog(p.fenster, "url", "https://a.de", kern.geraete(w / "H"), "aaaaaaaaaaaa")
            self.assertEqual([d.ziel.itemText(i) for i in range(d.ziel.count())], ["Alle anderen Geräte", "Laptop"])
            d.setStyleSheet(oberflaeche.STIL)
            bild = d.grab()
            self.assertFalse(bild.isNull())
            if os.environ.get("VDHANDOFF_BILD"):
                bild.save(os.environ["VDHANDOFF_BILD"])
            p.dienst.timer.stop()


if __name__ == "__main__":
    unittest.main()
