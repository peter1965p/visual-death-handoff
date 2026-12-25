"""Einstellungen von Handoff (Datei ~/.config/visual-death/handoff.json, nur für den Benutzer lesbar) und Merkliste der schon gesehenen Nachrichten."""
import json
import os
import socket
from dataclasses import asdict, dataclass
from pathlib import Path

from . import kern

KONFIG = Path(os.environ.get("VDHANDOFF_KONFIG", str(Path.home() / ".config/visual-death/handoff.json")))
GESEHEN = Path(os.environ.get("VDHANDOFF_GESEHEN", str(Path.home() / ".local/share/visual-death/handoff-gesehen.json")))
VORGABE_ORDNER = Path.home() / "Handoff"


@dataclass
class Einstellungen:
    geraet_id: str
    name: str
    ordner: str = str(VORGABE_ORDNER)
    kennwort: str = ""                 # leer = unverschlüsselt (der Ordner wird von PlexCloud nur per TLS übertragen)
    eingang: str = str(Path.home() / "Downloads" / "Handoff")

    @property
    def ordner_pfad(self) -> Path:
        return Path(self.ordner).expanduser()


def laden(datei: Path | None = None) -> Einstellungen:
    datei = datei or KONFIG
    try:
        d = json.loads(datei.read_text(encoding="utf-8"))
        bekannt = {k: d[k] for k in Einstellungen.__dataclass_fields__ if k in d}
        e = Einstellungen(**{"geraet_id": bekannt.pop("geraet_id", kern.neue_geraete_id()), "name": bekannt.pop("name", socket.gethostname()), **bekannt})
        if not kern.GERAET_MUSTER.match(e.geraet_id):
            e.geraet_id = kern.neue_geraete_id()
        return e
    except (OSError, ValueError, TypeError):
        return Einstellungen(kern.neue_geraete_id(), socket.gethostname())


def speichern(e: Einstellungen, datei: Path | None = None) -> None:
    datei = datei or KONFIG
    datei.parent.mkdir(parents=True, exist_ok=True)
    tmp = datei.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)          # enthält ggf. das Kennwort
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(asdict(e), f, ensure_ascii=False, indent=1)
    os.replace(tmp, datei)


def gesehen_laden(datei: Path | None = None) -> set[str]:
    try:
        return set(json.loads((datei or GESEHEN).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def gesehen_speichern(ids: set[str], datei: Path | None = None) -> None:
    datei = datei or GESEHEN
    datei.parent.mkdir(parents=True, exist_ok=True)
    datei.write_text(json.dumps(sorted(ids)[-500:]), encoding="utf-8")
