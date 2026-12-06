"""Le bus d'événements et le serveur du tableau de bord (sans IA, sans navigateur)."""
import json
import urllib.request

from recode.live import events
from recode.live.server import serve


def test_bus_server_and_replay(tmp_path):
    bus = events.start_bus(tmp_path)
    events.emit("agent_start", agent="scanner", role="scanner")
    events.emit("tool_call", agent="scanner", tool="Read", target="raw/pages/index.html", ok=True)
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "index.html").write_text("<h1>ok</h1>")

    url = serve(bus, tmp_path, port=8899, open_browser=False)
    page = urllib.request.urlopen(url).read().decode()
    assert "theme-toggle" in page
    assert urllib.request.urlopen(url + "out/site/index.html").read() == b"<h1>ok</h1>"
    try:
        urllib.request.urlopen(url + "out/../../etc/passwd")
        assert False, "chemin hors du dossier servi"
    except urllib.error.HTTPError as e:
        assert e.code in (403, 404)

    lines = (tmp_path / "events.jsonl").read_text().splitlines()
    assert [json.loads(l)["type"] for l in lines] == ["agent_start", "tool_call"]
    assert [e["type"] for e in events.load_bus(tmp_path).events] == ["agent_start", "tool_call"]
    assert events.agent_role("image-vasque") == "scanner"
    assert events.agent_role("builder-fix-2") == "builder"
