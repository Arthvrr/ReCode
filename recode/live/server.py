"""Petit serveur web local pour le tableau de bord (bibliothèque standard, aucune dépendance).

Routes :
    /              la page du tableau de bord (dashboard.html)
    /events        flux « Server-Sent Events » : le navigateur reste connecté et reçoit
                   chaque événement dès qu'il se produit (pas besoin de rafraîchir)
    /out/<chemin>  les fichiers du dossier de travail (nouveau site, miniatures, rapports)

Le serveur tourne dans un fil d'exécution (thread) séparé, pendant que les agents
travaillent dans le fil principal.
"""

from __future__ import annotations

import json
import mimetypes
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from .events import EventBus

DASHBOARD = Path(__file__).with_name("dashboard.html")


def _handler(bus: EventBus, out_dir: Path):
    root = out_dir.resolve()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # pas de bruit dans le terminal
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = unquote(urlparse(self.path).path)
            if path in ("/", "/index.html"):
                return self._send(200, DASHBOARD.read_bytes(), "text/html; charset=utf-8")
            if path == "/events":
                return self._stream()
            if path.startswith("/out/"):
                target = (root / path[len("/out/"):]).resolve()
                if target.is_dir():
                    target = target / "index.html"
                if not target.is_relative_to(root) or not target.is_file():
                    return self._send(404, b"introuvable", "text/plain")
                ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                    ctype += "; charset=utf-8"
                return self._send(200, target.read_bytes(), ctype)
            return self._send(404, b"introuvable", "text/plain")

        def _stream(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            sent = 0
            try:
                while True:
                    new = bus.wait_new(sent)
                    if not new:
                        self.wfile.write(b": ping\n\n")      # garde la connexion ouverte
                    for ev in new:
                        data = json.dumps(ev, ensure_ascii=False, default=str)
                        self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
                    sent += len(new)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass  # l'onglet a été fermé

    return Handler


def serve(bus: EventBus, out_dir: Path, port: int = 8765, open_browser: bool = True) -> str:
    """Démarre le serveur en arrière-plan et renvoie son adresse."""
    for p in range(port, port + 20):              # premier port libre
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), _handler(bus, out_dir))
            break
        except OSError:
            continue
    else:
        raise RuntimeError("Aucun port libre pour le tableau de bord.")
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    if open_browser:
        webbrowser.open(url)
    return url
