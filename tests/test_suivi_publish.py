"""Suivi des commerces, publication et pièces jointes du mail (sans réseau ni vrai GitHub)."""
import asyncio
import json
import urllib.request

import pytest

from recode import outreach, publish, visual
from recode.live.events import EventBus
from recode.live.server import serve


def _post(url, body, token):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-ReCode-Token": token})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_suivi_save_and_reload(tmp_path):
    url = serve(EventBus(), tmp_path, port=8810, open_browser=False, suivi_only=True)
    page = urllib.request.urlopen(url + "suivi").read().decode()
    token = page.split('const TOKEN = "')[1].split('"')[0]
    items = [{"id": "a", "name": "Au Tracteur", "url": "restaurant-au-tracteur.com",
              "steps": {"afaire": "2026-12-01", "contacte": "2026-12-03"}}]
    assert _post(url + "api/suivi", {"items": items}, "faux") == 403
    assert _post(url + "api/suivi", {"items": "pas une liste"}, token) == 400
    assert _post(url + "api/suivi", {"items": items}, token) == 200
    assert json.loads((tmp_path / "suivi.json").read_text())[0]["steps"]["contacte"] == "2026-12-03"
    assert json.loads(urllib.request.urlopen(url + "api/suivi").read())["items"] == items


def test_suivi_shared_by_site_dashboards(tmp_path):
    site = tmp_path / "exemple-be"; site.mkdir()
    url = serve(EventBus(), site, port=8830, open_browser=False)
    urllib.request.urlopen(url + "suivi")                         # la page existe aussi ici
    (tmp_path / "suivi.json").write_text('[{"id": "x", "name": "X"}]')
    assert json.loads(urllib.request.urlopen(url + "api/suivi").read())["items"][0]["name"] == "X"


def test_repo_name_and_sync(tmp_path):
    assert publish.repo_name_for("https://www.restaurant-au-tracteur.com") == "restaurant-au-tracteur"
    assert publish.repo_name_for("linspiration.be") == "linspiration"
    site, pub = tmp_path / "site", tmp_path / "publication"
    (site / "assets").mkdir(parents=True)
    (site / "index.html").write_text("v2")
    (pub / ".git").mkdir(parents=True)
    (pub / "ancienne-page.html").write_text("supprimée depuis")
    publish._sync(site, pub)
    assert (pub / "index.html").read_text() == "v2" and (pub / ".git").exists()
    assert not (pub / "ancienne-page.html").exists() and (pub / ".nojekyll").exists()


def test_email_uses_published_url_and_attaches_shots(tmp_path, monkeypatch):
    (tmp_path / "published.json").write_text('{"url": "https://moi.github.io/tracteur/"}')
    mail = outreach.build_email({"business": {"name": "Au Tracteur"}, "contact": {"emails": ["a@b.be"]}},
                                "tracteur", tmp_path)
    assert "https://moi.github.io/tracteur/" in mail["body"]

    (tmp_path / "apercu").mkdir()
    for n in ("apercu-contact.jpg", "apercu-index-telephone.jpg", "apercu-index.jpg"):
        (tmp_path / "apercu" / n).write_bytes(b"\xff\xd8\xff fake jpeg")
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def login(self, *a): pass
        def send_message(self, msg): sent.append(msg)
    monkeypatch.setattr(outreach.smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setenv("SMTP_USER", "moi@gmail.com"); monkeypatch.setenv("SMTP_PASSWORD", "x")
    info = outreach.send_email("a@b.be", "Objet", "Bonjour", tmp_path)
    names = [p.get_filename() for p in sent[0].iter_attachments()]
    assert names == ["apercu-index.jpg", "apercu-index-telephone.jpg", "apercu-contact.jpg"] == info["attachments"]


@pytest.mark.skipif(not visual.available(), reason="Playwright non installé")
def test_preview_shots(tmp_path):
    site = tmp_path / "site"; site.mkdir()
    (site / "index.html").write_text("<meta name=viewport content='width=device-width'><h1>Bonjour</h1>")
    (site / "contact.html").write_text("<h1>Contact</h1>")
    try:
        shots = asyncio.run(visual.preview_shots(site, tmp_path / "apercu"))
    except Exception as e:
        pytest.skip(f"navigateur indisponible : {e}")
    from PIL import Image
    sizes = {p.name: Image.open(p).size for p in shots}
    assert sizes == {"apercu-index.jpg": (1440, 900), "apercu-index-telephone.jpg": (780, 1688),
                     "apercu-contact.jpg": (1440, 900)}
