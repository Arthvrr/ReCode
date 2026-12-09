"""Petit serveur web local pour le tableau de bord (bibliothèque standard, aucune dépendance).

Routes :
    /              la page du tableau de bord (dashboard.html)
    /events        flux « Server-Sent Events » : le navigateur reste connecté et reçoit
                   chaque événement dès qu'il se produit (pas besoin de rafraîchir)
    /out/<chemin>  les fichiers du dossier de travail (nouveau site, miniatures, rapports)
    /api/email     le mail de prospection prêt à relire (GET) ; /api/email/send l'envoie (POST)
    /suivi         le suivi des commerces (tous les sites) ; /api/suivi le lit (GET) et l'enregistre (POST)
    /api/chat      le chat de retouches (GET : historique ; POST : nouvelle demande) ;
                   /api/chat/undo annule la dernière retouche (POST). Voir recode/chat.py.

Sécurité de l'envoi : n'importe quelle page web ouverte dans ton navigateur pourrait
essayer d'appeler http://127.0.0.1:8765/api/email/send. Pour l'empêcher, le serveur
crée un jeton secret au démarrage et l'écrit dans SA page ; une requête sans ce jeton
(ou venant d'un autre site) est refusée. C'est une protection « CSRF ».

Le serveur tourne dans un fil d'exécution (thread) séparé, pendant que les agents
travaillent dans le fil principal.
"""

from __future__ import annotations

import json
import mimetypes
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from .events import EventBus

DASHBOARD = Path(__file__).with_name("dashboard.html")
SUIVI = Path(__file__).with_name("suivi.html")


def _handler(bus: EventBus, out_dir: Path, settings=None, chat_ready: threading.Event | None = None,
             suivi_only: bool = False):
    root = out_dir.resolve()
    # Le suivi est commun à tous les sites : output/suivi.json (à côté des dossiers des sites).
    suivi_file = (root if suivi_only else root.parent) / "suivi.json"
    suivi_lock = threading.Lock()
    token = secrets.token_urlsafe(24)
    chat_lock = threading.Lock()          # une seule retouche à la fois

    def _run_retouch(message: str, confirmed: bool) -> None:
        """Tourne dans son propre fil : l'agent peut mettre plusieurs minutes."""
        import asyncio
        from ..chat import retouch
        try:
            asyncio.run(retouch(settings, message, confirmed))
        finally:
            chat_lock.release()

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
            if path in ("/", "/index.html") and suivi_only:
                self.send_response(302); self.send_header("Location", "/suivi"); self.end_headers()
                return
            if path == "/suivi":
                page = SUIVI.read_text(encoding="utf-8").replace("__RECODE_TOKEN__", token) \
                    .replace("__SUIVI_ONLY__", "1" if suivi_only else "0")
                return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            if path == "/api/suivi":
                with suivi_lock:
                    data = json.loads(suivi_file.read_text(encoding="utf-8")) if suivi_file.exists() else []
                return self._json(200, {"items": data})
            if path in ("/", "/index.html"):
                page = DASHBOARD.read_text(encoding="utf-8").replace("__RECODE_TOKEN__", token)
                return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            if path == "/api/email":
                return self._email()
            if path == "/api/chat":
                return self._chat_state()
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

        def _json(self, code: int, data: dict) -> None:
            self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _email(self):
            from ..outreach import attachments, build_email, smtp_ready
            cfile = root / "content.json"
            if not cfile.exists():
                return self._json(404, {"error": "content.json absent"})
            mail = build_email(json.loads(cfile.read_text(encoding="utf-8")), root.name, root)
            sent = root / "email_sent.json"
            mail.update(can_send=smtp_ready(), attachments=[str(f.relative_to(root)) for f in attachments(root)],
                        sent=json.loads(sent.read_text(encoding="utf-8")) if sent.exists() else None)
            return self._json(200, mail)

        def _authorized(self) -> bool:
            origin = self.headers.get("Origin", "")
            host = self.headers.get("Host", "")
            return self.headers.get("X-ReCode-Token") == token and (not origin or origin == f"http://{host}")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(min(n, 100_000)) or b"{}")

        def _chat_state(self):
            from ..chat import load_history
            ready = settings is not None and chat_ready is not None and chat_ready.is_set()
            return self._json(200, {
                "available": ready and (root / "site" / "index.html").exists(),
                "busy": chat_lock.locked(),
                "history": load_history(settings) if settings is not None else [],
            })

        def do_POST(self):
            path = urlparse(self.path).path
            if path not in ("/api/email/send", "/api/chat", "/api/chat/undo", "/api/suivi"):
                return self._json(404, {"error": "introuvable"})
            if not self._authorized():
                return self._json(403, {"error": "requête refusée (jeton invalide)"})
            try:
                data = self._body()
                if path == "/api/suivi":
                    items = data.get("items")
                    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
                        return self._json(400, {"error": "format invalide"})
                    with suivi_lock:
                        tmp = suivi_file.with_suffix(".tmp")
                        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
                        tmp.replace(suivi_file)        # écriture atomique : jamais de fichier à moitié écrit
                    return self._json(200, {"ok": True})
                if path == "/api/email/send":
                    from ..outreach import send_email
                    info = send_email(data.get("to", ""), data.get("subject", ""), data.get("body", ""), root,
                                      attach=bool(data.get("attach", True)))
                    return self._json(200, {"ok": True, "sent": info})
                if settings is None or chat_ready is None or not chat_ready.is_set():
                    return self._json(409, {"error": "Le chat est disponible une fois le lancement terminé "
                                                     "(avec --live, ou plus tard avec --show)."})
                if not chat_lock.acquire(blocking=False):
                    return self._json(409, {"error": "Une retouche est déjà en cours, patiente un instant."})
                if path == "/api/chat/undo":
                    try:
                        from ..chat import undo_last
                        return self._json(200, {"ok": True, "undone": undo_last(settings)})
                    finally:
                        chat_lock.release()
                message = str(data.get("message", "")).strip()[:2000]
                if not message:
                    chat_lock.release()
                    return self._json(400, {"error": "Message vide."})
                threading.Thread(target=_run_retouch, args=(message, bool(data.get("confirmed"))),
                                 daemon=True).start()
                return self._json(202, {"ok": True})
            except Exception as e:  # message lisible pour la page
                return self._json(400, {"error": str(e)})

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


def serve(bus: EventBus, out_dir: Path, port: int = 8765, open_browser: bool = True,
          settings=None, chat_ready: threading.Event | None = None, suivi_only: bool = False) -> str:
    """Démarre le serveur en arrière-plan et renvoie son adresse.

    settings + chat_ready : active le chat de retouches une fois chat_ready.set() appelé
    (quand le lancement est fini : on ne retouche pas un site en pleine construction)."""
    for p in range(port, port + 20):              # premier port libre
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), _handler(bus, out_dir, settings, chat_ready, suivi_only))
            break
        except OSError:
            continue
    else:
        raise RuntimeError("Aucun port libre pour le tableau de bord.")
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    if open_browser:
        webbrowser.open(url + ("suivi" if suivi_only else ""))
    return url
