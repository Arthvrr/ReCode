"""Tests du crawler sur un mini-site servi en local (pas besoin d'Internet)."""
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from recode.crawler import _best_from_srcset, _normalize_url, crawl

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def test_helpers():
    assert _best_from_srcset("a.jpg 300w, b.jpg 1200w, c.jpg 600w") == "b.jpg"
    assert _normalize_url("https://x.be/contact/#top") == "https://x.be/contact"


def test_crawl_local_site(tmp_path):
    root = tmp_path / "www"
    (root / "contact").mkdir(parents=True)
    (root / "logo.png").write_bytes(PNG)
    (root / "photo.png").write_bytes(PNG)
    (root / "index.html").write_text(
        '<html><head><title>Accueil</title></head><body><img class="logo" src="logo.png">'
        '<div style="background-image:url(photo.png)"></div>'
        '<a href="/contact/">Contact</a><a href="tel:071000000">Appeler</a>'
        '<a href="https://www.facebook.com/test">FB</a></body></html>')
    (root / "contact" / "index.html").write_text(
        '<html><body><h1>Contact</h1><a href="mailto:a@b.be">a@b.be</a><a href="/">Accueil</a></body></html>')

    handler = partial(SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a, **k: None
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        res = crawl(f"http://127.0.0.1:{server.server_port}/", tmp_path / "raw", log=lambda *a: None)
    finally:
        server.shutdown()

    assert len(res.pages) == 2
    assert res.phones == ["071000000"] and res.emails == ["a@b.be"]
    assert res.socials == ["https://www.facebook.com/test"]
    files = {i.file for i in res.images}
    assert {"logo.png", "photo.png"} <= files
    assert (tmp_path / "raw" / "crawl.json").exists()
