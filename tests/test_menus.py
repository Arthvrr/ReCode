"""Cartes / tarifs lus dans les images, srcset Wix, journaux cachés aux agents."""
import json

import pytest
from PIL import Image

from recode.agents.gemini_backend import ToolError, Workspace
from recode.checks import ground_content
from recode.crawler import _best_from_srcset
from recode.images import _flatten


def _raw(tmp_path):
    raw = tmp_path / "raw"
    (raw / "pages").mkdir(parents=True)
    (raw / "pages" / "index.txt").write_text("Au Tracteur\nCarte des boissons")
    (raw / "image_texts.json").write_text(json.dumps({"carte.png": "BIÈRES AU FÛT\nJupiler 25cl 3,20\nKriek 25cl 3,80"}))
    return raw


def test_menu_from_image_text_is_grounded(tmp_path):
    content = {"menus": [{"title": "Boissons", "sections": [{"name": "Bières au fût", "items": [
        {"name": "Jupiler", "size": "25cl", "price": "3,20"},
        {"name": "Kriek", "price": "9,99"},                       # prix inventé -> retiré
        {"name": "Leffe Royale", "price": "4,50"},                # article inventé -> retiré
    ]}]}]}
    removed = ground_content(content, _raw(tmp_path))
    items = content["menus"][0]["sections"][0]["items"]
    assert [i["name"] for i in items] == ["Jupiler", "Kriek"]
    assert items[0]["price"] == "3,20" and "price" not in items[1]
    assert len(removed) == 2


def test_srcset_with_commas_in_urls():
    s = ("https://static.wixstatic.com/media/a.jpg/v1/fill/w_480,h_300,q_85/a.jpg 1x, "
         "https://static.wixstatic.com/media/a.jpg/v1/fill/w_960,h_600,q_85/a.jpg 2x")
    assert _best_from_srcset(s).endswith("w_960,h_600,q_85/a.jpg")
    assert _best_from_srcset("a.jpg 480w,b.jpg 800w") == "b.jpg"


def test_transparent_png_becomes_white():
    im = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    assert _flatten(im).getpixel((5, 5)) == (255, 255, 255)


def test_logs_are_hidden_from_agents(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "scanner.jsonl").write_text("secret Jupiler")
    (tmp_path / "site.txt").write_text("Jupiler")
    ws = Workspace(tmp_path, None)
    with pytest.raises(ToolError):
        ws.Read("logs/scanner.jsonl")
    out, _ = ws.Grep("Jupiler")
    assert "logs" not in out and "site.txt" in out


def test_design_direction_is_stable_and_palette_from_logo(tmp_path):
    from recode.design import DIRECTIONS, design_brief, pick_direction
    assert pick_direction("a.be") == pick_direction("a.be") in DIRECTIONS
    assert pick_direction("a.be", "affiche") == "affiche"
    (tmp_path / "images").mkdir()
    Image.new("RGB", (50, 50), (200, 60, 20)).save(tmp_path / "images" / "logo.png")
    brief, info = design_brief("a.be", {"images": [{"file": "logo.png", "role": "logo", "keep": True}]}, tmp_path)
    assert info["colors_from"] == "logo" and info["colors"][0] == "#c83c14"
    assert "Polices" in brief


def test_menu_item_keeps_core_name(tmp_path):
    content = {"menus": [{"title": "Boissons", "sections": [{"items": [
        {"name": "Kriek (cerise / bouteille)", "price": "3,80"}]}]}]}
    ground_content(content, _raw(tmp_path))
    assert content["menus"][0]["sections"][0]["items"][0]["name"] == "Kriek"
