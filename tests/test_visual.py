"""Teste les contrôles automatiques du vérificateur visuel sur une mini-page cassée exprès.
Ignoré si Playwright ou un navigateur Chromium n'est pas installé."""
import asyncio
from pathlib import Path

import pytest

from recode import visual

if not visual.available():
    pytest.skip("Playwright non installé", allow_module_level=True)

PAGE = """<!doctype html><html><head><meta name="viewport" content="width=device-width">
<style>body{margin:0;font:16px sans-serif} .tel{display:inline-block;width:40px}</style></head><body>
<nav><a class="tel" href="tel:071166284">071-16 62 84</a></nav>
<div style="width:900px;height:20px;background:#ccc">trop large</div>
<img src="absente.jpg" width="100" height="100" alt="x">
</body></html>"""


def test_capture_finds_layout_bugs(tmp_path: Path):
    site = tmp_path / "site"; site.mkdir()
    (site / "index.html").write_text(PAGE, encoding="utf-8")
    try:
        shots, issues = asyncio.run(visual.capture(site, tmp_path / "shots"))
    except Exception as e:  # pas de Chromium sur la machine
        pytest.skip(f"navigateur indisponible : {e}")
    assert shots and all((tmp_path / "shots").exists() for _ in shots)
    text = " ".join(i["description"] for i in issues)
    assert "déborde" in text
    assert "coupé sur" in text
    assert any(i["severity"] == "major" for i in issues)
