"""Tests des nouveaux garde-fous : ancrage dans l'ancien site, doublons d'images."""
from pathlib import Path

from PIL import Image, ImageDraw

from recode.checks import check_old_credit, ground_content
from recode.images import analyze_images

OLD = """L'Inspiration - C'est tout vert!
Appelez-nous au 071-16 62 84 pour toute question et pour commander.
Je pense à toi
Tél.: 071/16 62 84
© Copyright 2026. L'Inspiration - Fleuriste. Une création ARSOMA."""


def _raw(tmp_path: Path) -> Path:
    raw = tmp_path / "raw"
    (raw / "pages").mkdir(parents=True)
    (raw / "pages" / "index.txt").write_text(OLD, encoding="utf-8")
    return raw


def test_ground_content_removes_inventions(tmp_path):
    content = {
        "business": {"name": "L'Inspiration", "tagline": "C'est tout vert !",
                     "description": "Fleuriste passionné proposant des bouquets de qualité."},
        "contact": {"phones": ["071-16 62 84", "071/16 62 84"]},
        "services": [{"name": "Livraison", "source_quote": "livraison gratuite"},
                     {"name": "Commandes", "source_quote": "pour toute question et pour commander"}],
        "pages": [{"url": "/", "title": "Accueil", "sections": [
            {"text": "Appelez-nous au 071-16 62 84 pour toute question et pour commander.\n"
                     "Vingt ans d'expérience à votre service"}]}],
        "images": [{"file": "a.jpg", "role": "gallery", "keep": True, "caption": "Je pense à toi"},
                   {"file": "b.jpg", "role": "gallery", "keep": True, "caption": "Bouquet de mariée"}],
    }
    removed = " | ".join(ground_content(content, _raw(tmp_path)))
    assert "tagline" not in removed                         # existe (à la ponctuation près)
    assert "description" in removed and "Livraison" in removed
    assert "Vingt ans" in removed and "Bouquet de mariée" in removed
    assert [s["name"] for s in content["services"]] == ["Commandes"]
    assert content["contact"]["phones"] == ["071-16 62 84"]  # doublon de format retiré
    assert content["images"][0]["caption"] == "Je pense à toi"


def test_old_agency_credit_is_blocking(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<p>© 2026 L'Inspiration. Une création ARSOMA.</p>")
    issues = check_old_credit({"old_site_credit": "ARSOMA"}, site)
    assert issues and issues[0]["severity"] == "blocking"


def test_analyze_images_finds_duplicates(tmp_path):
    raw = tmp_path / "raw"
    (raw / "images").mkdir(parents=True)
    big = Image.new("RGB", (1200, 800), "white")
    ImageDraw.Draw(big).ellipse((200, 100, 900, 700), fill="red")
    big.save(raw / "images" / "rose-1200.jpg")
    big.resize((300, 200)).save(raw / "images" / "rose-300.jpg")        # même photo, plus petite
    big.save(raw / "images" / "rose-copie.jpg")                          # copie exacte
    other = Image.new("RGB", (800, 800), "white")
    ImageDraw.Draw(other).rectangle((0, 0, 400, 800), fill="green")
    other.save(raw / "images" / "autre.jpg")

    infos = {i["file"]: i for i in analyze_images(raw)}
    assert infos["rose-1200.jpg"]["duplicate_of"] is None
    assert infos["rose-300.jpg"]["duplicate_of"] in ("rose-1200.jpg", "rose-copie.jpg")
    assert infos["autre.jpg"]["duplicate_of"] is None
    assert (tmp_path / infos["autre.jpg"]["thumb"]).exists()
