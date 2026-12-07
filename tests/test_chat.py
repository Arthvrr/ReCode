"""Chat de retouches et mode --flex, sans appeler de vraie IA (l'agent est simulé)."""
import asyncio
import json
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from recode import chat
from recode.agents.base import AgentRun
from recode.config import INTERACTIVE, Settings, flex_mode


def _site(tmp_path: Path) -> Settings:
    s = Settings(url="https://exemple.be", out_dir=tmp_path, provider="gemini", model="gemini-3.8-flash", visual=False)
    (s.raw_dir / "pages").mkdir(parents=True)
    (s.raw_dir / "pages" / "index.html").write_text("<p>Tél 071 16 62 84</p>", encoding="utf-8")
    s.site_dir.mkdir()
    (s.site_dir / "index.html").write_text('<meta name="viewport" content="width=device-width">'
                                           '<h1>Galerie</h1><a href="tel:071166284">071 16 62 84</a>', encoding="utf-8")
    s.content_json.write_text(json.dumps({"business": {"name": "X"}, "contact": {"phones": ["071 16 62 84"]}}),
                              encoding="utf-8")
    return s


def _fake_agent(monkeypatch, seen: list):
    async def fake(**kw):
        seen.append(kw)
        assert INTERACTIVE.get() is True          # jamais en Flex pendant une retouche
        p = kw["writable_dir"] / "index.html"
        p.write_text(p.read_text(encoding="utf-8").replace("Galerie", "Nos photos"), encoding="utf-8")
        return AgentRun(name=kw["name"], text="J'ai renommé le titre en **Nos photos**.", cost_usd=0.01)
    monkeypatch.setattr(chat, "run_agent", fake)


def test_retouch_then_undo(tmp_path, monkeypatch):
    s = _site(tmp_path)
    seen: list = []
    _fake_agent(monkeypatch, seen)
    entry = asyncio.run(chat.retouch(s, "Renomme Galerie en Nos photos"))
    assert entry["status"] == "ok" and entry["remaining"] == []
    assert "Nos photos" in (s.site_dir / "index.html").read_text(encoding="utf-8")
    assert "Renomme Galerie" in seen[0]["prompt"] and seen[0]["writable_dir"] == s.site_dir
    assert "Retouche n°1" in (s.out_dir / "REPORT.md").read_text(encoding="utf-8")

    chat.undo_last(s)
    assert "Galerie" in (s.site_dir / "index.html").read_text(encoding="utf-8")
    assert chat.load_history(s)[0]["status"] == "annulée"
    with pytest.raises(ValueError):
        chat.undo_last(s)                           # plus rien à annuler


def test_confirmed_fact_is_recorded_and_removed_on_undo(tmp_path, monkeypatch):
    s = _site(tmp_path)
    _fake_agent(monkeypatch, [])
    asyncio.run(chat.retouch(s, "Nouveau numéro mobile : 0475 12 34 56", confirmed=True))
    facts = json.loads(s.content_json.read_text(encoding="utf-8"))["merchant_facts"]
    assert facts and facts[0]["text"].startswith("Nouveau numéro")
    chat.undo_last(s)
    assert json.loads(s.content_json.read_text(encoding="utf-8"))["merchant_facts"] == []


def test_agent_error_is_reported_not_raised(tmp_path, monkeypatch):
    s = _site(tmp_path)

    async def boom(**kw):
        raise RuntimeError("402 crédits épuisés")
    monkeypatch.setattr(chat, "run_agent", boom)
    entry = asyncio.run(chat.retouch(s, "Change la couleur"))
    assert entry["status"] == "erreur" and "402" in entry["reply"]


def test_flex_mode(monkeypatch):
    monkeypatch.setenv("RECODE_FLEX", "1")
    assert flex_mode()
    tok = INTERACTIVE.set(True)
    assert not flex_mode()
    INTERACTIVE.reset(tok)
    monkeypatch.delenv("RECODE_FLEX")
    assert not flex_mode()


def test_server_chat_endpoints(tmp_path, monkeypatch):
    from recode.live.events import EventBus
    from recode.live.server import serve
    s = _site(tmp_path)
    _fake_agent(monkeypatch, [])
    ready = threading.Event()
    url = serve(EventBus(), s.out_dir, port=8790, open_browser=False, settings=s, chat_ready=ready)
    token = urllib.request.urlopen(url).read().decode().split('const TOKEN = "')[1].split('"')[0]

    def post(path, body, tok=token):
        req = urllib.request.Request(url + path.lstrip("/"), data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-ReCode-Token": tok})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    assert post("/api/chat", {"message": "x"}, tok="faux")[0] == 403
    assert post("/api/chat", {"message": "x"})[0] == 409           # lancement pas fini
    ready.set()
    assert post("/api/chat", {"message": "Renomme Galerie"})[0] == 202
    for _ in range(50):
        state = json.loads(urllib.request.urlopen(url + "api/chat").read())
        if not state["busy"] and state["history"]:
            break
        time.sleep(0.1)
    assert state["available"] and state["history"][0]["status"] == "ok"
    assert post("/api/chat/undo", {})[0] == 200
