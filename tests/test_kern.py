import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from vdhandoff import kern  # noqa: E402

JETZT = datetime(2026, 12, 25, 15, 0, 0)
A, B, C = "aaaaaaaaaaaa", "bbbbbbbbbbbb", "cccccccccccc"       # drei Geräte


class Zwei(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.o = Path(self.t.name) / "Handoff"

    def tearDown(self):
        self.t.cleanup()

    def test_seite_von_a_nach_b_und_nicht_zurueck_an_a(self):
        n = kern.senden(self.o, A, "Kleiner", "url", "https://example.org/seite?x=1", jetzt=JETZT)
        bei_b, _ = kern.neue(self.o, B, set(), JETZT)
        self.assertEqual([x.id for x in bei_b], [n.id])
        self.assertEqual((bei_b[0].art, bei_b[0].inhalt, bei_b[0].von_name), ("url", "https://example.org/seite?x=1", "Kleiner"))
        self.assertEqual(kern.neue(self.o, A, set(), JETZT)[0], [])                    # eigene Nachrichten nie an sich selbst
        self.assertEqual(kern.neue(self.o, B, {n.id}, JETZT)[0], [])                   # schon gesehen

    def test_adressierung(self):
        kern.senden(self.o, A, "Kleiner", "text", "nur für B", an=B, jetzt=JETZT)
        self.assertEqual(len(kern.neue(self.o, B, set(), JETZT)[0]), 1)
        self.assertEqual(kern.neue(self.o, C, set(), JETZT)[0], [])
        kern.senden(self.o, A, "Kleiner", "text", "für alle", jetzt=JETZT)
        self.assertEqual(len(kern.neue(self.o, C, set(), JETZT)[0]), 1)

    def test_abgelaufene_werden_nicht_zugestellt_und_nur_eigene_aufgeraeumt(self):
        n = kern.senden(self.o, A, "Kleiner", "text", "alt", jetzt=JETZT)
        spaeter = JETZT + timedelta(hours=25)
        self.assertEqual(kern.neue(self.o, B, set(), spaeter)[0], [])
        self.assertEqual(kern.aufraeumen(self.o, B, spaeter), [])                       # B räumt A's Nachricht nicht weg
        self.assertTrue((self.o / "nachrichten" / f"{n.id}.json").exists())
        self.assertEqual(kern.aufraeumen(self.o, A, spaeter), [n.id])
        self.assertFalse((self.o / "nachrichten" / f"{n.id}.json").exists())

    def test_halb_synchronisierte_nachricht_wird_uebersprungen(self):
        kern.ordner_vorbereiten(self.o)
        (self.o / "nachrichten" / ("a" * 32 + ".json")).write_text('{"id": "aaaa')           # abgeschnitten
        (self.o / "nachrichten" / ".halb.json.tmp").write_text("x")
        self.assertEqual(kern.neue(self.o, B, set(), JETZT), ([], []))
        kern.senden(self.o, A, "K", "text", "ok", jetzt=JETZT)
        self.assertEqual(len(kern.neue(self.o, B, set(), JETZT)[0]), 1)

    def test_geraete_liste(self):
        kern.geraet_melden(self.o, A, "Kleiner", JETZT)
        kern.geraet_melden(self.o, B, "Laptop", JETZT)
        self.assertEqual({g["name"] for g in kern.geraete(self.o).values()}, {"Kleiner", "Laptop"})

    def test_zurueckziehen(self):
        n = kern.senden(self.o, A, "K", "text", "weg damit", jetzt=JETZT)
        kern.zurueckziehen(self.o, n.id)
        self.assertEqual(kern.neue(self.o, B, set(), JETZT)[0], [])
        with self.assertRaises(kern.HandoffFehler):
            kern.zurueckziehen(self.o, "../../etc")


class Dateien(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.o = Path(self.t.name) / "Handoff"
        self.q = Path(self.t.name) / "bericht.pdf"
        self.q.write_bytes(b"%PDF-1.4 inhalt" * 100)

    def tearDown(self):
        self.t.cleanup()

    def test_datei_kommt_unveraendert_an_und_ueberschreibt_nichts(self):
        n = kern.senden(self.o, A, "Kleiner", "datei", "", datei=self.q, jetzt=JETZT)
        bei_b = kern.neue(self.o, B, set(), JETZT)[0][0]
        eingang = Path(self.t.name) / "Eingang"
        z1 = kern.datei_holen(self.o, bei_b, eingang)
        z2 = kern.datei_holen(self.o, bei_b, eingang)
        self.assertEqual(z1.read_bytes(), self.q.read_bytes())
        self.assertEqual((z1.name, z2.name), ("bericht.pdf", "bericht (1).pdf"))
        self.assertEqual(n.groesse, len(self.q.read_bytes()))

    def test_unvollstaendig_synchronisierte_datei_wird_abgelehnt(self):
        kern.senden(self.o, A, "K", "datei", "", datei=self.q, jetzt=JETZT)
        n = kern.neue(self.o, B, set(), JETZT)[0][0]
        (self.o / "dateien" / n.id / "bericht.pdf").write_bytes(b"halb")
        with self.assertRaises(kern.HandoffFehler):
            kern.datei_holen(self.o, n, Path(self.t.name) / "E")

    def test_name_mit_pfadtricks(self):
        for roh, soll in (("../../etc/passwd", "passwd"), ("..", "Datei"), (".bashrc", "bashrc"), ("a\\b\\c.txt", "c.txt"), ("", "Datei")):
            self.assertEqual(kern.dateiname_sauber(roh), soll, roh)

    def test_grenzen(self):
        with self.assertRaises(kern.HandoffFehler):
            kern.senden(self.o, A, "K", "datei", "", datei=Path(self.t.name) / "gibt-es-nicht")
        with self.assertRaises(kern.HandoffFehler):
            kern.senden(self.o, A, "K", "text", "x" * (kern.MAX_TEXT + 1))
        with self.assertRaises(kern.HandoffFehler):
            kern.senden(self.o, A, "K", "text", "   ")


class Sicherheit(unittest.TestCase):
    def test_nur_webadressen(self):
        for gut in ("http://a.de", "https://a.de/x?y=1#z"):
            self.assertEqual(kern.url_pruefen(gut), gut)
        for schlecht in ("javascript:alert(1)", "file:///etc/passwd", "data:text/html,x", "--help", "-o/tmp/x", "ftp://a.de", "https://", "https:///x", "https://a.de/x y", "https://a.de\n--x", "", "  ", "vscode://x"):
            with self.assertRaises(kern.HandoffFehler, msg=schlecht):
                kern.url_pruefen(schlecht)

    def test_unbekannte_art_und_ziel(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(kern.HandoffFehler):
                kern.senden(Path(t), A, "K", "befehl", "rm -rf /", jetzt=JETZT)
            with self.assertRaises(kern.HandoffFehler):
                kern.senden(Path(t), A, "K", "text", "x", an="../x", jetzt=JETZT)

    def test_boeswillige_nachricht_im_ordner(self):
        with tempfile.TemporaryDirectory() as t:
            o = Path(t)
            kern.ordner_vorbereiten(o)
            ok = {"id": "d" * 32, "von": A, "von_name": "x", "an": "*", "art": "url", "inhalt": "https://a.de", "zeit": "2026-12-25T15:00:00", "gueltig_bis": "2026-12-26T15:00:00"}
            (o / "nachrichten" / ("d" * 32 + ".json")).write_text(json.dumps(ok))
            (o / "nachrichten" / ("e" * 32 + ".json")).write_text(json.dumps({**ok, "id": "d" * 32}))          # Name ≠ Inhalt
            (o / "nachrichten" / ("f" * 32 + ".json")).write_text(json.dumps({**ok, "id": "f" * 32, "art": "befehl"}))
            (o / "nachrichten" / ("1" * 32 + ".json")).write_text(json.dumps({**ok, "id": "1" * 32, "von": "../../x"}))
            gefunden, fehler = kern.neue(o, B, set(), JETZT)
            self.assertEqual([n.id for n in gefunden], ["d" * 32])
            self.assertEqual(len(fehler), 3)


class Verschluesselung(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.o = Path(self.t.name) / "H"

    def tearDown(self):
        self.t.cleanup()

    def test_mit_kennwort_steht_nichts_lesbares_im_ordner(self):
        n = kern.senden(self.o, A, "Kleiner", "text", "Geheimes Kennwort hunter2", kennwort="gemeinsam", jetzt=JETZT)
        roh = (self.o / "nachrichten" / f"{n.id}.json").read_text()
        self.assertNotIn("hunter2", roh)
        self.assertNotIn("Kleiner", roh)
        gefunden, fehler = kern.neue(self.o, B, set(), JETZT, "gemeinsam")
        self.assertEqual((gefunden[0].inhalt, gefunden[0].von_name, fehler), ("Geheimes Kennwort hunter2", "Kleiner", []))

    def test_falsches_oder_fehlendes_kennwort(self):
        kern.senden(self.o, A, "K", "text", "x", kennwort="richtig", jetzt=JETZT)
        self.assertEqual(kern.neue(self.o, B, set(), JETZT, "falsch")[0], [])
        self.assertTrue(kern.neue(self.o, B, set(), JETZT, "falsch")[1])
        self.assertTrue(kern.neue(self.o, B, set(), JETZT, "")[1])

    def test_manipulierte_nachricht_wird_erkannt(self):
        n = kern.senden(self.o, A, "K", "text", "x", kennwort="k", jetzt=JETZT)
        p = self.o / "nachrichten" / f"{n.id}.json"
        d = json.loads(p.read_text())
        d["daten"] = d["daten"][:-4] + ("AAAA" if not d["daten"].endswith("AAAA") else "BBBB")
        p.write_text(json.dumps(d))
        self.assertEqual(kern.neue(self.o, B, set(), JETZT, "k")[0], [])

    def test_verschluesselte_datei(self):
        q = Path(self.t.name) / "geheim.txt"
        q.write_bytes(b"streng geheim")
        n = kern.senden(self.o, A, "K", "datei", "", kennwort="k", datei=q, jetzt=JETZT)
        self.assertNotIn(b"streng geheim", b"".join(p.read_bytes() for p in (self.o / "dateien" / n.id).iterdir()))
        bei_b = kern.neue(self.o, B, set(), JETZT, "k")[0][0]
        self.assertEqual(kern.datei_holen(self.o, bei_b, Path(self.t.name) / "E", "k").read_bytes(), b"streng geheim")
        with self.assertRaises(kern.HandoffFehler):
            kern.datei_holen(self.o, bei_b, Path(self.t.name) / "E2", "falsch")


if __name__ == "__main__":
    unittest.main()
