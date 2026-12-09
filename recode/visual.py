"""Vérification VISUELLE du nouveau site (Playwright = un vrai navigateur piloté par Python).

Le Vérificateur « texte » lit le contenu des pages mais ne VOIT pas le rendu : un numéro
de téléphone coupé sur deux lignes, une photo floue ou une galerie bancale lui échappent.
Ici, deux couches, comme pour le reste de ReCode :

    1. Du CODE (gratuit, précis) : on ouvre chaque page en téléphone, tablette et
       ordinateur, et on mesure dans le navigateur :
         - la page déborde-t-elle sur le côté (barre de défilement horizontale) ?
         - un lien du menu, un bouton, un numéro ou un prix est-il coupé sur 2 lignes ?
         - une image est-elle affichée plus grande que sa vraie taille (floue) ou cassée ?
         - y a-t-il des erreurs JavaScript ?
    2. Une IA qui REGARDE les captures d'écran (un modèle multimodal) et signale ce que
       le code ne sait pas mesurer : alignements, vides, contrastes, éléments qui se
       chevauchent, rendu peu professionnel.

Installation (une fois) :  pip install -e ".[visual]"  puis  playwright install chromium
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from PIL import Image

from .live.events import emit

WIDTHS = {"telephone": 375, "tablette": 768, "ordinateur": 1280}
MAX_SHOT_HEIGHT = 1800      # on découpe les pages longues en morceaux lisibles

# Mesures faites DANS la page (JavaScript exécuté par le navigateur).
DOM_CHECKS_JS = r"""
() => {
  const out = [];
  const vw = window.innerWidth;
  if (document.documentElement.scrollWidth > vw + 2)
    out.push({kind: "overflow", detail: `la page déborde sur le côté (${document.documentElement.scrollWidth}px pour ${vw}px d'écran)`});
  const label = (el) => (el.innerText || el.getAttribute("aria-label") || el.tagName).trim().replace(/\s+/g, " ").slice(0, 60);
  const visible = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none"; };
  // Textes courts qui ne devraient jamais passer à la ligne : menu, boutons, téléphones, prix.
  const short = document.querySelectorAll('nav a, header a, button, .btn, a[href^="tel:"], [class*="price"], [class*="prix"]');
  for (const el of short) {
    if (!visible(el)) continue;
    const t = (el.innerText || "").trim();
    if (!t || t.length > 40 || !/\s/.test(t)) continue;
    // Lignes de TEXTE réellement occupées (on ignore les icônes, et les boîtes qui se chevauchent = même ligne).
    const rects = [];
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (!n.textContent.trim()) continue;
      const r = document.createRange(); r.selectNodeContents(n);
      for (const b of r.getClientRects()) if (b.width > 1 && b.height > 1) rects.push(b);
    }
    rects.sort((a, b) => a.top - b.top);
    let lines = 0, bottom = -1e9;
    for (const b of rects) { if (b.top >= bottom - 2) { lines++; bottom = b.bottom; } else bottom = Math.max(bottom, b.bottom); }
    const tops = { size: lines };
    if (tops.size >= 2) out.push({kind: "wrap", key: el.matches('nav a, header a, a[href^="tel:"], button, .btn'), detail: `« ${label(el)} » est coupé sur ${tops.size} lignes`});
  }
  for (const img of document.images) {
    if (!visible(img)) continue;
    if (img.complete && img.naturalWidth === 0) { out.push({kind: "broken", detail: `image cassée : ${img.getAttribute("src")}`}); continue; }
    const shown = img.getBoundingClientRect().width;
    if (img.naturalWidth && shown > img.naturalWidth * 1.25 && shown > 200)
      out.push({kind: "blurry", detail: `image agrandie (floue) : ${img.getAttribute("src")} affichée à ${Math.round(shown)}px pour ${img.naturalWidth}px réels`});
  }
  return out;
}
"""


def available() -> bool:
    try:
        import playwright.async_api  # noqa: F401
        return True
    except ImportError:
        return False


async def _launch(p):
    """Chromium de Playwright ; sinon le Chrome installé sur la machine."""
    exe = os.environ.get("RECODE_CHROME")
    if exe:
        return await p.chromium.launch(executable_path=exe)
    try:
        return await p.chromium.launch()
    except Exception:
        return await p.chromium.launch(channel="chrome")


def _split(png: Path, out_prefix: Path, max_w: int = 1000) -> list[Path]:
    """Réduit et découpe une capture pleine page en morceaux (moins de tokens, plus lisible)."""
    parts = []
    with Image.open(png) as im:
        im = im.convert("RGB")
        if im.width > max_w:
            im = im.resize((max_w, int(im.height * max_w / im.width)))
        for i, top in enumerate(range(0, im.height, MAX_SHOT_HEIGHT)):
            if i >= 4:                               # au-delà, c'est répétitif : on s'arrête
                break
            crop = im.crop((0, top, im.width, min(im.height, top + MAX_SHOT_HEIGHT)))
            path = out_prefix.with_name(f"{out_prefix.name}-{i + 1}.jpg")
            crop.save(path, "JPEG", quality=78)
            parts.append(path)
    png.unlink(missing_ok=True)
    return parts


async def capture(site_dir: Path, shots_dir: Path) -> tuple[list[dict], list[dict]]:
    """Ouvre chaque page à 3 largeurs. Renvoie (captures, problèmes mesurés par le code)."""
    from playwright.async_api import async_playwright

    shots_dir.mkdir(parents=True, exist_ok=True)
    for old in shots_dir.glob("*.jpg"):
        old.unlink()
    shots, issues = [], []
    pages = sorted(site_dir.glob("*.html"), key=lambda p: (p.name != "index.html", p.name))
    async with async_playwright() as p:
        browser = await _launch(p)
        try:
            for html in pages:
                for device, width in WIDTHS.items():
                    page = await browser.new_page(viewport={"width": width, "height": 900})
                    errors: list[str] = []
                    page.on("pageerror", lambda e, errs=errors: errs.append(str(e)))
                    try:
                        await page.goto(html.resolve().as_uri(), wait_until="networkidle", timeout=20000)
                    except Exception:
                        pass                          # polices lentes : on capture quand même
                    await page.wait_for_timeout(400)  # animations d'apparition
                    found = await page.evaluate(DOM_CHECKS_JS)
                    for f in found:
                        issues.append({"severity": "major" if f["kind"] in ("overflow", "broken") or (f["kind"] == "wrap" and f.get("key")) else "minor",
                                       "category": "affichage", "source": "contrôle automatique (navigateur)",
                                       "location": f"{html.name} ({device}, {width}px)", "description": f["detail"],
                                       "fix": "Corriger le CSS pour cette largeur d'écran."})
                    for e in errors[:3]:
                        issues.append({"severity": "major", "category": "affichage",
                                       "source": "contrôle automatique (navigateur)",
                                       "location": f"{html.name} ({device})", "description": f"erreur JavaScript : {e[:200]}",
                                       "fix": "Corriger script.js."})
                    png = shots_dir / f"{html.stem}-{device}.png"
                    await page.screenshot(path=str(png), full_page=True)
                    await page.close()
                    for part in _split(png, shots_dir / f"{html.stem}-{device}"):
                        shots.append({"page": html.name, "device": device, "width": width,
                                      "file": str(part.relative_to(shots_dir.parent.parent))})
        finally:
            await browser.close()
    # Un même défaut vu à plusieurs largeurs = une seule ligne.
    uniq, seen = [], set()
    for i in issues:
        key = (i["location"].split(" (")[0], i["description"])
        if key not in seen:
            seen.add(key)
            uniq.append(i)
    return shots, uniq


SYSTEM_PROMPT = """Tu es le VÉRIFICATEUR VISUEL de ReCode : un directeur artistique et expert UX \
exigeant. Tu regardes des captures d'écran d'un site vitrine pour un petit commerce, en \
téléphone (375 px), tablette (768 px) et ordinateur (1280 px). Tu ne juges pas le contenu \
(un autre agent le fait) mais le RENDU :
- textes coupés ou mal passés à la ligne (menu, boutons, téléphone, prix), textes qui débordent ;
- éléments qui se chevauchent, mal alignés, marges incohérentes, grands vides inexpliqués ;
- galeries bancales (colonne étroite isolée, tailles incohérentes, trous) ;
- images floues, déformées, mal recadrées (visage ou sujet coupé) ;
- contraste insuffisant, texte illisible sur une photo ;
- menu mobile inutilisable, bouton trop petit pour le doigt, en-tête qui mange l'écran ;
- tout ce qui fait « pas fini » ou « pas professionnel ».
Ne signale que ce que tu VOIS sur une capture, en citant la page et la largeur. Pas de goûts \
personnels sur les couleurs ou les polices choisies. Sévérité : "major" = visible et gênant ; \
"minor" = détail. Si tout est propre, liste vide.
"""

PROMPT = """Ouvre chaque capture ci-dessous avec l'outil Read (une par une) et regarde-la \
attentivement, puis rends la liste des défauts visuels selon le schéma.

Captures (page, appareil, fichier) :
{shots}

Défauts déjà mesurés automatiquement par le navigateur (inutile de les répéter) :
{auto}
"""


async def visual_review(settings, content: dict, round_no: int, issues_schema: dict, log=print):
    """Captures + mesures + agent visuel. Renvoie (problèmes, AgentRun ou None)."""
    from .agents.base import run_agent

    shots_dir = settings.reports_dir / f"captures-tour-{round_no}"
    shots, auto = await capture(settings.site_dir, shots_dir)
    log(f"  · captures : {len(shots)} images, {len(auto)} défaut(s) mesuré(s) par le navigateur")
    emit("screenshots", round=round_no, shots=shots, auto=auto)
    listing = "\n".join(f"- {s['page']} · {s['device']} ({s['width']}px) : {s['file']}" for s in shots)
    run = await run_agent(
        provider=settings.provider, name=f"visuel-{round_no}", system_prompt=SYSTEM_PROMPT,
        prompt=PROMPT.format(shots=listing, auto=json.dumps(auto, ensure_ascii=False, indent=1) or "(aucun)"),
        cwd=settings.out_dir, tools=["Read"], model=settings.model, log_dir=settings.out_dir / "logs",
        output_schema=issues_schema, effort="medium", max_turns=len(shots) + 4,
        max_budget_usd=settings.max_budget_usd, log=log)
    seen = []
    if isinstance(run.structured, dict):
        for i in run.structured.get("issues", []):
            i.setdefault("category", "affichage")
            i["source"] = "agent visuel"
            seen.append(i)
    return auto + seen, run


# ---------------------------------------------------------------- captures pour le mail

DESKTOP_VIEW = (1440, 900)      # haut de chaque page, comme sur un écran d'ordinateur
PHONE_VIEW = (390, 844)         # accueil sur téléphone (format iPhone, écran Retina)


async def preview_shots(site_dir: Path, dest_dir: Path) -> list[Path]:
    """Une capture par page HTML du site (haut de page, sur ordinateur) + l'accueil sur téléphone.
    Ces images partent en pièces jointes du mail de prospection."""
    from playwright.async_api import async_playwright

    pages = sorted(site_dir.glob("*.html"), key=lambda p: (p.name != "index.html", p.name))
    if not pages:
        return []
    dest_dir.mkdir(parents=True, exist_ok=True)
    for old in dest_dir.glob("apercu-*.jpg"):       # pages supprimées depuis : on repart de zéro
        old.unlink()
    jobs = [(p, f"apercu-{p.stem}.jpg", DESKTOP_VIEW, 1, False) for p in pages]
    if (site_dir / "index.html").exists():
        jobs.insert(1, (site_dir / "index.html", "apercu-index-telephone.jpg", PHONE_VIEW, 2, True))
    out = []
    async with async_playwright() as p:
        browser = await _launch(p)
        try:
            for html, name, (w, h), scale, mobile in jobs:
                page = await browser.new_page(viewport={"width": w, "height": h},
                                              device_scale_factor=scale, is_mobile=mobile, has_touch=mobile)
                try:
                    await page.goto(html.resolve().as_uri(), wait_until="networkidle", timeout=20000)
                except Exception:
                    pass
                await page.wait_for_timeout(800)          # polices et animations d'apparition
                png = dest_dir / (Path(name).stem + ".png")
                await page.screenshot(path=str(png))
                await page.close()
                with Image.open(png) as im:
                    im.convert("RGB").save(dest_dir / name, "JPEG", quality=82, optimize=True)
                png.unlink()
                out.append(dest_dir / name)
        finally:
            await browser.close()
    return out


def preview_dir(out_dir: Path) -> Path:
    return out_dir / "apercu"


async def refresh_preview(out_dir: Path, log=print) -> list[Path]:
    """Refait les captures du mail ; ne fait jamais échouer le lancement."""
    if not available():
        return []
    try:
        shots = await preview_shots(out_dir / "site", preview_dir(out_dir))
    except Exception as e:
        log(f"  ⚠ captures pour le mail impossibles : {e}")
        return []
    emit("preview_shots", files=[str(s.relative_to(out_dir)) for s in shots])
    return shots
