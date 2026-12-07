"""E-mail de prospection : modèle sans IA, envoi protégé, pas de double envoi."""
import json
import re
import urllib.error
import urllib.request

import pytest

from recode import outreach
from recode.live import events
from recode.live.server import serve

CONTENT = {"business": {"name": "L'Inspiration"}, "source_url": "https://www.linspiration.be",
           "contact": {"emails": ["info@linspiration.be"], "address": {"city": "Sart-Dames-Avelines"}}}


def test_build_email_fills_template(monkeypatch):
    monkeypatch.setenv("RECODE_SITE_URL", "https://arthvrr.github.io/{slug}/")
    monkeypatch.setenv("RECODE_REGION", "Villers-la-Ville")
    m = outreach.build_email(CONTENT, "linspiration-be")
    assert m["to"] == "info@linspiration.be"
    assert m["subject"] == "Une proposition pour le site de L'Inspiration"
    assert "https://arthvrr.github.io/linspiration-be/" in m["body"]
    assert "linspiration.be, tout en gardant votre adresse e-mail info@linspiration.be" in m["body"]
    assert "Villers-la-Ville" in m["body"] and "{" not in m["body"] and "\n\n\n" not in m["body"]


def test_send_once_only(tmp_path, monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def login(self, u, p): pass
        def send_message(self, msg): sent.append(msg)

    monkeypatch.setattr(outreach.smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setenv("SMTP_USER", "moi@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "x")
    with pytest.raises(ValueError):
        outreach.send_email("pas-une-adresse", "s", "b", tmp_path)
    outreach.send_email("info@linspiration.be", "Objet", "Bonjour", tmp_path)
    assert sent[0]["To"] == "info@linspiration.be"
    with pytest.raises(RuntimeError, match="Déjà envoyé"):
        outreach.send_email("info@linspiration.be", "Objet", "Bonjour", tmp_path)


def test_server_email_api_requires_token(tmp_path, monkeypatch):
    monkeypatch.delenv("SMTP_USER", raising=False)
    (tmp_path / "content.json").write_text(json.dumps(CONTENT))
    url = serve(events.start_bus(tmp_path), tmp_path, port=8920, open_browser=False)
    m = json.load(urllib.request.urlopen(url + "api/email"))
    assert m["to"] == "info@linspiration.be" and m["can_send"] is False and m["sent"] is None

    def post(headers):
        req = urllib.request.Request(url + "api/email/send", data=b'{"to": "info@linspiration.be"}',
                                     headers={"Content-Type": "application/json", **headers}, method="POST")
        try:
            return urllib.request.urlopen(req).status, None
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    assert post({})[0] == 403                                        # sans jeton
    token = re.search(r'const TOKEN = "([^"]+)"', urllib.request.urlopen(url).read().decode()).group(1)
    assert post({"X-ReCode-Token": token, "Origin": "https://evil.example"})[0] == 403   # autre site
    code, err = post({"X-ReCode-Token": token})
    assert code == 400 and "SMTP" in err["error"]                     # bon jeton, mais pas de SMTP
