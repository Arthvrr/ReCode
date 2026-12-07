"""Le « bus d'événements » : comment le tableau de bord sait ce que font les agents.

Partout dans le code, on appelle `emit("type", donnée=...)` quand quelque chose
se passe (un agent démarre, utilise un outil, écrit un fichier...). Chaque
événement est :
    - gardé en mémoire (le serveur web les envoie au navigateur en direct),
    - écrit dans <out>/events.jsonl (on peut revoir un lancement plus tard).

Si aucun bus n'est actif (lancement sans --live), emit() ne fait rien : le reste
du code n'a pas à s'en soucier. C'est le patron « publish / subscribe ».
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

_bus: "EventBus | None" = None


class EventBus:
    def __init__(self, path: Path | None = None, replay: list[dict] | None = None):
        self.events: list[dict] = list(replay or [])
        self.cond = threading.Condition()   # réveille les connexions du navigateur
        self.start = time.time()
        self.file = path.open("a", encoding="utf-8") if path else None

    def emit(self, type_: str, **data) -> None:
        event = {"type": type_, "ts": time.time(), "t": round(time.time() - self.start, 2), **data}
        with self.cond:
            event["id"] = len(self.events)
            self.events.append(event)
            self.cond.notify_all()
        if self.file:
            self.file.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
            self.file.flush()

    def wait_new(self, after: int, timeout: float = 15.0) -> list[dict]:
        """Renvoie les événements d'index >= after (attend s'il n'y en a pas encore)."""
        with self.cond:
            if len(self.events) <= after:
                self.cond.wait(timeout)
            return self.events[after:]


def start_bus(out_dir: Path) -> EventBus:
    global _bus
    path = out_dir / "events.jsonl"
    path.write_text("", encoding="utf-8")       # un fichier par lancement
    _bus = EventBus(path)
    return _bus


def load_bus(out_dir: Path) -> EventBus:
    """Recharge un lancement passé (pour le revoir dans le tableau de bord)."""
    global _bus
    path = out_dir / "events.jsonl"
    events = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    # Les nouveaux événements (retouches faites depuis le chat) s'ajoutent au même fichier.
    _bus = EventBus(path, replay=events)
    return _bus


def emit(type_: str, **data) -> None:
    if _bus is not None:
        try:
            _bus.emit(type_, **data)
        except Exception:  # le tableau de bord ne doit jamais faire planter un lancement
            pass


def agent_role(name: str) -> str:
    """Rattache un agent à sa colonne du tableau de bord."""
    if name.startswith(("image-", "scanner")):
        return "scanner"
    if name.startswith(("builder", "retouche")):
        return "builder"
    if name.startswith(("verifier", "visuel")):
        return "verifier"
    return "other"
