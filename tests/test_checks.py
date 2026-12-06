"""Tests des contrôles automatiques (aucun appel à l'IA, gratuits et instantanés).

Lancer : python -m pytest
"""
from pathlib import Path

from recode.checks import normalize_phone, run_checks

CONTENT = {
    "business": {"name": "Boulangerie Test"},
    "contact": {
        "phones": ["071/16 62 84"],
        "emails": ["info@test.be"],
        "address": {"street": "Rue Haute 5", "postal_code": "1495", "city": "Villers"},
    },
    "opening_hours": [
        {"day": "lundi", "closed": False, "slots": [{"open": "13:00", "close": "18:00"}]},
        {"day": "mardi", "closed": True, "slots": []},
    ],
    "social": [],
    "pages": [],
    "images": [{"file": "pain.jpg", "role": "gallery", "keep": True}],
}

GOOD_HTML = """<!doctype html><html><head><meta name="viewport" content="width=device-width">
</head><body><a href="tel:+3271166284">071 16 62 84</a> <a href="mailto:info@test.be">info@test.be</a>
Rue Haute 5, 1495 Villers. Lundi 13h–18h, mardi fermé. <img src="assets/img/pain.jpg" alt=""></body></html>"""


def _make_site(tmp_path: Path, html: str) -> tuple[Path, Path]:
    site = tmp_path / "site"
    (site / "assets" / "img").mkdir(parents=True)
    (site / "assets" / "img" / "pain.jpg").write_bytes(b"x")
    (site / "index.html").write_text(html, encoding="utf-8")
    raw = tmp_path / "raw"
    (raw / "pages").mkdir(parents=True)
    (raw / "pages" / "index.html").write_text("Tél 071/16 62 84 info@test.be", encoding="utf-8")
    return site, raw


def test_normalize_phone_formats():
    assert normalize_phone("+32 71 16 62 84") == normalize_phone("071-16 62 84") == "071166284"


def test_good_site_has_no_issue(tmp_path):
    site, raw = _make_site(tmp_path, GOOD_HTML)
    assert run_checks(CONTENT, site, raw) == []


def test_detects_missing_phone_and_invented_email(tmp_path):
    html = GOOD_HTML.replace("071 16 62 84", "").replace("tel:+3271166284", "#")
    html = html.replace("</body>", "contact@faux.be 02 555 12 34</body>")
    site, raw = _make_site(tmp_path, html)
    descriptions = " ".join(i["description"] for i in run_checks(CONTENT, site, raw))
    assert "071/16 62 84" in descriptions        # oubli
    assert "contact@faux.be" in descriptions     # e-mail inventé
    assert "02 555 12 34" in descriptions        # numéro inventé


def test_detects_wrong_hours_and_missing_image(tmp_path):
    html = GOOD_HTML.replace("13h–18h", "14h–19h").replace('<img src="assets/img/pain.jpg" alt="">', "")
    site, raw = _make_site(tmp_path, html)
    issues = run_checks(CONTENT, site, raw)
    cats = {i["category"] for i in issues}
    assert "horaires" in cats and "images" in cats
