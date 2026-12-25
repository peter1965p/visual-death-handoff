"""Kern von Handoff: Nachrichten zwischen Geräten über einen gemeinsamen (synchronisierten) Ordner. Ohne Qt, vollständig testbar.

Aufbau im Ordner:
    nachrichten/<id>.json     eine Nachricht (Seite, Text oder Datei), optional verschlüsselt
    dateien/<id>/<name>       die Datei zu einer Datei-Nachricht
    geraete/<geraet-id>.json  Name und „zuletzt gesehen“ jedes Geräts

Jedes Gerät löscht nur seine **eigenen** Nachrichten (nach Ablauf), damit sich die Synchronisation nie um dieselbe Datei streitet.
Es wird nie etwas ausgeführt: Seiten (nur http/https) und Dateien öffnet der Benutzer selbst, Text landet erst nach „Annehmen“ in der Zwischenablage.
"""
import base64
import json
import os
import re
import shutil
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

ARTEN = ("url", "text", "datei")
GUELTIG = timedelta(hours=24)
MAX_TEXT = 64 * 1024
MAX_DATEI = 200 * 1024 * 1024
ID_MUSTER = re.compile(r"^[0-9a-f]{32}$")
GERAET_MUSTER = re.compile(r"^[0-9a-z-]{8,40}$")
ALLE = "*"


class HandoffFehler(Exception):
    pass


@dataclass
class Nachricht:
    id: str
    von: str
    von_name: str
    an: str
    art: str
    inhalt: str                    # Seite: Adresse · Text: der Text · Datei: Dateiname
    zeit: str
    gueltig_bis: str
    groesse: int = 0
    extra: dict = field(default_factory=dict)

    def abgelaufen(self, jetzt: datetime) -> bool:
        return datetime.fromisoformat(self.gueltig_bis) < jetzt

    def kurz(self) -> str:
        if self.art == "url":
            return self.inhalt if len(self.inhalt) <= 80 else self.inhalt[:77] + "…"
        if self.art == "datei":
            return self.inhalt
        erste = self.inhalt.strip().splitlines()[0] if self.inhalt.strip() else ""
        return (erste[:77] + "…") if len(erste) > 80 else erste


def neue_geraete_id() -> str:
    return uuid.uuid4().hex[:12]


# ---------- Prüfungen ----------

def url_pruefen(url: str) -> str:
    """Nur echte Webadressen (http/https mit Rechnername). Alles andere (javascript:, file:, data:, Optionen wie --help) wird abgelehnt."""
    url = url.strip()
    if not url or any(c in url for c in "\r\n\t ") or url.startswith("-"):
        raise HandoffFehler("Das ist keine gültige Webadresse.")
    teile = urlsplit(url)
    if teile.scheme not in ("http", "https") or not teile.hostname:
        raise HandoffFehler("Nur http- und https-Adressen werden weitergegeben.")
    return url


def dateiname_sauber(name: str) -> str:
    """Nur der Dateiname, ohne Pfad, ohne Steuerzeichen; nie leer, nie „.“ oder „..“."""
    name = os.path.basename(name.replace("\\", "/")).strip()
    name = "".join(c for c in name if c.isprintable() and c not in '<>:"|?*').lstrip(".") or "Datei"
    return name[:150]


# ---------- Verschlüsselung (optional, gemeinsames Kennwort) ----------

def _schluessel(kennwort: str, salz: bytes) -> bytes:
    return Scrypt(salt=salz, length=32, n=2 ** 15, r=8, p=1).derive(kennwort.encode("utf-8"))


def verschluesseln(klartext: bytes, kennwort: str) -> dict:
    salz, nonce = os.urandom(16), os.urandom(12)
    daten = AESGCM(_schluessel(kennwort, salz)).encrypt(nonce, klartext, b"vdhandoff1")
    return {"v": 1, "verschluesselt": True, "salz": base64.b64encode(salz).decode(), "nonce": base64.b64encode(nonce).decode(),
            "daten": base64.b64encode(daten).decode()}


def entschluesseln(huelle: dict, kennwort: str) -> bytes:
    try:
        salz, nonce, daten = (base64.b64decode(huelle[k]) for k in ("salz", "nonce", "daten"))
        return AESGCM(_schluessel(kennwort, salz)).decrypt(nonce, daten, b"vdhandoff1")
    except (InvalidTag, KeyError, ValueError) as e:
        raise HandoffFehler("Das Kennwort passt nicht (oder die Nachricht ist beschädigt).") from e


# ---------- Ordner ----------

def ordner_vorbereiten(ordner: Path) -> None:
    for u in ("nachrichten", "dateien", "geraete"):
        (ordner / u).mkdir(parents=True, exist_ok=True)


def _atomar_schreiben(ziel: Path, daten: bytes) -> None:
    """Erst unter anderem Namen schreiben, dann umbenennen: die Synchronisation sieht nie eine halbe Nachricht (Leser lesen nur *.json)."""
    tmp = ziel.with_name(f".{ziel.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_bytes(daten)
    os.replace(tmp, ziel)


def geraet_melden(ordner: Path, geraet_id: str, name: str, jetzt: datetime) -> None:
    ordner_vorbereiten(ordner)
    _atomar_schreiben(ordner / "geraete" / f"{geraet_id}.json", json.dumps({"id": geraet_id, "name": name, "zuletzt": jetzt.isoformat(timespec="seconds")}, ensure_ascii=False).encode())


def geraete(ordner: Path) -> dict[str, dict]:
    ergebnis = {}
    for p in sorted((ordner / "geraete").glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if GERAET_MUSTER.match(str(d.get("id", ""))):
                ergebnis[d["id"]] = d
        except (OSError, ValueError):
            continue
    return ergebnis


# ---------- Senden ----------

def senden(ordner: Path, von: str, von_name: str, art: str, inhalt: str, an: str = ALLE, kennwort: str = "", jetzt: datetime | None = None,
           datei: Path | None = None) -> Nachricht:
    """Eine Nachricht in den Ordner legen. Für `art="datei"` ist `datei` der Pfad der Quelldatei (sie wird in den Ordner kopiert)."""
    jetzt = jetzt or datetime.now()
    if art not in ARTEN:
        raise HandoffFehler("Unbekannte Art.")
    if an != ALLE and not GERAET_MUSTER.match(an):
        raise HandoffFehler("Unbekanntes Zielgerät.")
    nid, groesse = uuid.uuid4().hex, 0
    if art == "url":
        inhalt = url_pruefen(inhalt)
    elif art == "text":
        if not inhalt.strip():
            raise HandoffFehler("Der Text ist leer.")
        if len(inhalt.encode("utf-8")) > MAX_TEXT:
            raise HandoffFehler("Der Text ist zu lang (höchstens 64 KB).")
    else:
        if datei is None or not datei.is_file():
            raise HandoffFehler("Die Datei gibt es nicht.")
        groesse = datei.stat().st_size
        if groesse > MAX_DATEI:
            raise HandoffFehler("Die Datei ist zu groß (höchstens 200 MB).")
        inhalt = dateiname_sauber(datei.name)
    ordner_vorbereiten(ordner)
    if art == "datei":
        ziel = ordner / "dateien" / nid
        ziel.mkdir()
        daten_pfad = ziel / inhalt
        if kennwort:     # auch die Datei verschlüsseln: Dateiname bleibt (steht ohnehin in der Nachricht, die ist verschlüsselt, der Ordner aber nicht)
            daten_pfad = ziel / "daten.vdh"
            _atomar_schreiben(daten_pfad, json.dumps(verschluesseln(datei.read_bytes(), kennwort)).encode())
        else:
            shutil.copy2(datei, daten_pfad)
    n = Nachricht(nid, von, von_name, an, art, inhalt, jetzt.isoformat(timespec="seconds"), (jetzt + GUELTIG).isoformat(timespec="seconds"), groesse)
    roh = json.dumps(asdict(n), ensure_ascii=False).encode("utf-8")
    if kennwort:
        # Absender, Ziel und Ablauf bleiben lesbar (zum Zustellen und Aufräumen), alles Inhaltliche geht in die verschlüsselte Hülle
        geheim = {k: v for k, v in asdict(n).items() if k in ("art", "inhalt", "groesse", "von_name")}
        offen = {"id": nid, "von": von, "an": an, "zeit": n.zeit, "gueltig_bis": n.gueltig_bis, **verschluesseln(json.dumps(geheim, ensure_ascii=False).encode(), kennwort)}
        roh = json.dumps(offen, ensure_ascii=False).encode("utf-8")
    _atomar_schreiben(ordner / "nachrichten" / f"{nid}.json", roh)
    return n


# ---------- Empfangen ----------

def nachricht_lesen(pfad: Path, kennwort: str = "") -> Nachricht:
    d = json.loads(pfad.read_text(encoding="utf-8"))
    if d.get("verschluesselt"):
        if not kennwort:
            raise HandoffFehler("verschlüsselt, aber kein Kennwort eingestellt")
        d = {**{k: d[k] for k in ("id", "von", "an", "zeit", "gueltig_bis")}, **json.loads(entschluesseln(d, kennwort))}
    if not ID_MUSTER.match(str(d.get("id", ""))) or d.get("art") not in ARTEN or not GERAET_MUSTER.match(str(d.get("von", ""))):
        raise HandoffFehler("ungültige Nachricht")
    if d["id"] != pfad.stem:
        raise HandoffFehler("Name und Inhalt passen nicht zusammen")
    d.setdefault("von_name", "")
    d.setdefault("groesse", 0)
    return Nachricht(**{k: d[k] for k in ("id", "von", "von_name", "an", "art", "inhalt", "zeit", "gueltig_bis", "groesse")})


def neue(ordner: Path, geraet_id: str, gesehen: set[str], jetzt: datetime, kennwort: str = "") -> tuple[list[Nachricht], list[str]]:
    """Neue, an dieses Gerät (oder alle) gerichtete, nicht abgelaufene Nachrichten anderer Geräte. Zweiter Wert: Fehlermeldungen."""
    gefunden, fehler = [], []
    for p in sorted((ordner / "nachrichten").glob("*.json")):
        if p.stem in gesehen:
            continue
        try:
            n = nachricht_lesen(p, kennwort)
        except HandoffFehler as e:
            fehler.append(f"{p.stem[:8]}: {e}")
            continue
        except (OSError, ValueError):
            continue          # halb synchronisiert oder kaputt: beim nächsten Mal wieder versuchen
        if n.von == geraet_id or n.an not in (ALLE, geraet_id) or n.abgelaufen(jetzt):
            continue
        gefunden.append(n)
    return sorted(gefunden, key=lambda n: n.zeit), fehler


def datei_holen(ordner: Path, n: Nachricht, ziel_ordner: Path, kennwort: str = "") -> Path:
    """Die Datei einer Datei-Nachricht in `ziel_ordner` ablegen (ohne etwas zu überschreiben) und den Pfad zurückgeben."""
    quelle_ordner = ordner / "dateien" / n.id
    name = dateiname_sauber(n.inhalt)
    ziel_ordner.mkdir(parents=True, exist_ok=True)
    ziel = ziel_ordner / name
    zaehler = 1
    while ziel.exists():
        ziel = ziel_ordner / f"{Path(name).stem} ({zaehler}){Path(name).suffix}"
        zaehler += 1
    verschl = quelle_ordner / "daten.vdh"
    if verschl.is_file():
        if not kennwort:
            raise HandoffFehler("verschlüsselt, aber kein Kennwort eingestellt")
        ziel.write_bytes(entschluesseln(json.loads(verschl.read_text()), kennwort))
        return ziel
    quelle = quelle_ordner / name
    if not quelle.is_file():
        raise HandoffFehler("Die Datei ist noch nicht synchronisiert.")
    if n.groesse and quelle.stat().st_size != n.groesse:
        raise HandoffFehler("Die Datei ist noch nicht vollständig synchronisiert.")
    shutil.copy2(quelle, ziel)
    return ziel


def aufraeumen(ordner: Path, geraet_id: str, jetzt: datetime, kennwort: str = "") -> list[str]:
    """Eigene abgelaufene Nachrichten samt Dateien löschen (fremde nie)."""
    weg = []
    for p in (ordner / "nachrichten").glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("von") == geraet_id and datetime.fromisoformat(d["gueltig_bis"]) < jetzt and ID_MUSTER.match(p.stem):
                p.unlink()
                shutil.rmtree(ordner / "dateien" / p.stem, ignore_errors=True)
                weg.append(p.stem)
        except (OSError, ValueError, KeyError):
            continue
    return weg


def zurueckziehen(ordner: Path, nid: str) -> None:
    if not ID_MUSTER.match(nid):
        raise HandoffFehler("ungültige Kennung")
    (ordner / "nachrichten" / f"{nid}.json").unlink(missing_ok=True)
    shutil.rmtree(ordner / "dateien" / nid, ignore_errors=True)
