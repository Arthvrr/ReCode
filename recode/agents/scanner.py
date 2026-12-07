"""Étape 1b : l'agent SCANNER.

Entrée  : raw/ produit par le crawler (textes des pages, HTML, images, crawl.json)
Sortie  : content.json (données structurées) + content.md (version lisible)

Son rôle est de *comprendre* le site : qui est le commerce, quels sont ses
horaires, ses services, quelles photos sont importantes, lesquelles sont des
doublons ou des déchets techniques. Il ne crée rien : il range et il classe.

Il n'a que des outils de LECTURE. Pour économiser des tokens, on lui donne
directement dans sa consigne le texte des pages et la description des images
(faite à part, voir images.py) : il n'a presque plus besoin d'outils.
Sa réponse finale est un
JSON imposé par CONTENT_SCHEMA : le SDK refuse une réponse qui n'y correspond pas.
C'est ce qu'on appelle une « sortie structurée » : le code Python peut ensuite
s'y fier sans deviner.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..checks import ground_content
from ..config import Settings
from ..images import analyze_images, describe_images
from ..live.events import emit
from .base import AgentRun, run_agent

_STR = {"type": "string"}
_STR_LIST = {"type": "array", "items": _STR}

_QUOTE = {"type": "string", "description": "Citation EXACTE de l'ancien site qui prouve l'information"}

CONTENT_SCHEMA: dict = {
    "type": "object",
    "required": ["business", "contact", "opening_hours", "pages", "images"],
    "properties": {
        "business": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": _STR,
                "activity": _STR,          # ex. "Fleuriste" (déduit, autorisé)
                "tagline": _STR,           # slogan, recopié tel quel
                "description": _STR,       # texte de présentation RECOPIÉ, seulement s'il existe
                "legal_name": _STR,        # seulement si présenté comme raison sociale (SRL, SA...)
                "vat_number": _STR,
                "bank_account": _STR,
                "language": _STR,
            },
        },
        "contact": {
            "type": "object",
            "properties": {
                "phones": _STR_LIST,       # un numéro = une entrée, même s'il est écrit de 2 façons
                "emails": _STR_LIST,
                "address": {
                    "type": "object",
                    "properties": {
                        "street": _STR, "postal_code": _STR, "city": _STR,
                        "country": _STR, "full": _STR,
                    },
                },
                "map_url": _STR,
            },
        },
        "opening_hours": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["day", "closed", "slots"],
                "properties": {
                    "day": {"type": "string", "enum": ["lundi", "mardi", "mercredi", "jeudi",
                                                         "vendredi", "samedi", "dimanche"]},
                    "closed": {"type": "boolean"},
                    "slots": {"type": "array", "items": {
                        "type": "object", "required": ["open", "close"],
                        "properties": {"open": _STR, "close": _STR}}},  # format HH:MM
                },
            },
        },
        "opening_hours_raw": _STR,         # horaires recopiés mot pour mot
        "opening_hours_notes": _STR,       # remarque ÉCRITE sur le site (ex. "fermé en août")
        "social": {"type": "array", "items": {
            "type": "object", "required": ["platform", "url"],
            "properties": {"platform": _STR, "url": _STR}}},
        "services": {"type": "array", "items": {   # seulement ceux ÉCRITS sur le site
            "type": "object", "required": ["name", "source_quote"],
            "properties": {"name": _STR, "description": _STR, "source_quote": _QUOTE}}},
        "pages": {"type": "array", "items": {
            "type": "object", "required": ["url", "title", "sections"],
            "properties": {
                "url": _STR, "title": _STR,
                "purpose": _STR,           # ex. "accueil", "contact", "galerie"
                "sections": {"type": "array", "items": {
                    "type": "object", "required": ["text"],
                    "properties": {"heading": _STR, "text": _STR}}},
            }}},
        "images": {"type": "array", "items": {
            "type": "object", "required": ["file", "role", "keep"],
            "properties": {
                "file": _STR,              # nom du fichier dans raw/images/
                "role": {"type": "string", "enum": ["logo", "favicon", "hero", "gallery", "product", "shop",
                                                      "team", "background", "icon", "other"]},
                "keep": {"type": "boolean"},   # false = doublon, miniature, image technique
                "caption": _STR,           # légende ÉCRITE sur l'ancien site
                "description": _STR,       # ce qu'on voit (reprendre la description fournie)
                "page": _STR,
            }}},
        # Cartes / menus / listes de prix, article par article (texte des pages OU des images)
        "menus": {"type": "array", "items": {
            "type": "object", "required": ["title", "sections"],
            "properties": {
                "title": _STR,             # ex. "Carte des boissons", "Tarifs coupe"
                "source": _STR,            # page ou fichier image d'où vient la carte
                "notes": _STR,             # ex. "Prix TVAC", recopié
                "sections": {"type": "array", "items": {
                    "type": "object", "required": ["items"],
                    "properties": {
                        "name": _STR,      # ex. "Bières au fût"
                        "items": {"type": "array", "items": {
                            "type": "object", "required": ["name"],
                            "properties": {"name": _STR, "description": _STR,
                                           "price": _STR, "size": _STR}}},  # prix et quantité tels qu'écrits
                    }}},
            }}},
        "legal": _STR_LIST,                # mentions légales, copyright (sans le crédit de l'agence)
        "old_site_credit": _STR,           # ex. "ARSOMA" : agence qui a fait l'ANCIEN site
        "other_facts": {"type": "array", "items": {
            "type": "object", "required": ["label", "value", "source_quote"],
            "properties": {"label": _STR, "value": _STR, "source_quote": _QUOTE}}},
        "uncertain": _STR_LIST,            # ce qui est ambigu ou contradictoire
    },
}

SYSTEM_PROMPT = """Tu es l'agent SCANNER de ReCode. ReCode refait le site web de petits commerces \
(fleuriste, boulangerie, coiffeur, artisan...). Un crawler a déjà téléchargé tout l'ancien site. \
Ton travail : en extraire TOUTES les informations utiles, de façon fidèle et structurée. Un \
autre agent construira le nouveau site uniquement à partir de ce que tu produis : ce que tu \
oublies sera perdu, ce que tu inventes sera publié.

Tu es un EXTRACTEUR, pas un rédacteur :
- Recopie les textes tels qu'ils sont écrits (tu peux corriger les espaces et retours à la ligne, \
pas les mots). Ne résume pas, ne reformule pas, ne complète rien avec tes connaissances.
- "description" : uniquement un vrai texte de présentation présent sur le site. S'il n'y en a \
pas, omets le champ. Ne fabrique JAMAIS une description à partir des légendes des photos.
- "services" : uniquement des services ÉCRITS comme tels sur le site, avec la citation exacte \
dans source_quote. Une légende de photo ("Tournesols") n'est pas un service.
- "legal_name" : uniquement si le site présente explicitement une raison sociale.
- Les crédits de l'agence qui a créé l'ancien site ("Une création X", "Site réalisé par X") vont \
dans old_site_credit, jamais dans legal ni ailleurs.
- Un même numéro écrit de deux façons ("071-16 62 84" et "071/16 62 84") = une seule entrée.
- Si une information est absente, omets le champ. Si elle est ambiguë, note-le dans "uncertain".
- CARTES, MENUS, TARIFS : c'est souvent l'information la plus précieuse (restaurant, coiffeur, \
garage...). Recopie-les ENTIÈREMENT dans "menus", article par article, avec prix et quantités \
tels qu'écrits, qu'ils viennent du texte des pages ou du texte lu dans les images \
(text_in_image). Ne les mets pas aussi dans "pages". Une image dont tout le contenu est \
recopié dans "menus" : keep=false (le nouveau site l'affichera en texte, c'est mieux).
- Ignore la navigation répétée et les éléments techniques ("Skip to content"). Les textes du \
pied de page (adresse, TVA...) comptent, une seule fois.

Un contrôle automatique vérifiera ensuite que chaque texte figure mot pour mot sur l'ancien site, \
et supprimera tout le reste.
"""

PROMPT_TEMPLATE = """Analyse l'ancien site {url}. Tout ce qu'il faut est ci-dessous ; utilise les \
outils (Read, Grep sur raw/pages/*.html) seulement si une information te manque, par exemple \
pour savoir quelle légende va avec quelle image.

=== TEXTE DES PAGES ===
{pages}

=== DONNÉES DU CRAWLER (liens, contacts, réseaux sociaux, JSON-LD) ===
{crawl}

=== IMAGES (déjà analysées : doublons repérés, descriptions faites à partir des photos) ===
{images}

Consignes pour les images : toutes les images de la liste doivent apparaître dans "images". \
keep=false pour les doublons (duplicate_of), les images inutilisables, les favicons et les \
logos d'autres entreprises. Reprends la description fournie. La légende ("caption") est le \
texte écrit à côté de l'image sur l'ancien site (souvent son alt ou le texte de la galerie).

Horaires : remplis opening_hours pour les 7 jours si le site les donne (format HH:MM, \
ex. "13h" -> "13:00"), et recopie la version brute dans opening_hours_raw.

Rends le JSON final selon le schéma imposé.
"""


def _pages_block(raw_dir: Path) -> str:
    out = []
    for txt in sorted((raw_dir / "pages").glob("*.txt")):
        out.append(f"--- page raw/pages/{txt.name} ---\n{txt.read_text(encoding='utf-8', errors='replace')}")
    return "\n\n".join(out)


def _crawl_block(crawl: dict) -> str:
    keep = {k: crawl.get(k) for k in ("start_url", "phones", "emails", "socials", "external_links",
                                      "files", "json_ld")}
    keep["pages"] = [{k: p.get(k) for k in ("url", "title", "meta_description", "headings")}
                     for p in crawl.get("pages", [])]
    return json.dumps(keep, ensure_ascii=False, indent=1)


def _images_block(infos: list[dict], crawl: dict) -> str:
    ctx = {i.get("file"): i for i in crawl.get("images", [])}
    rows = []
    for i in infos:
        c = ctx.get(i["file"], {})
        rows.append({k: v for k, v in {
            "file": i["file"], "size": f"{i.get('width', '?')}x{i.get('height', '?')}",
            "duplicate_of": i.get("duplicate_of"), "context": c.get("context"), "alt": c.get("alt"),
            "pages": c.get("found_on"), "description": i.get("description"), "kind": i.get("kind"),
            "usable": i.get("usable"),
            "text_in_image": i.get("transcript") or i.get("visible_text"),
        }.items() if v not in (None, "", [])})
    return json.dumps(rows, ensure_ascii=False, indent=1)


def render_markdown(content: dict) -> str:
    """Transforme content.json en Markdown lisible (même idée que contenu_pour_ia.md).

    Fait en Python, pas par l'IA : c'est une simple mise en forme, déterministe.
    """
    b = content.get("business", {})
    c = content.get("contact", {})
    out = [f"# {b.get('name', 'Commerce')}", ""]
    for key, label in [("activity", "Activité"), ("tagline", "Slogan"), ("legal_name", "Raison sociale"),
                       ("vat_number", "TVA"), ("bank_account", "Banque")]:
        if b.get(key):
            out.append(f"- **{label}** : {b[key]}")
    if b.get("description"):
        out += ["", b["description"]]
    out += ["", "## Contact", ""]
    for p in c.get("phones", []):
        out.append(f"- Téléphone : {p}")
    for e in c.get("emails", []):
        out.append(f"- E-mail : {e}")
    addr = c.get("address", {})
    if addr:
        out.append(f"- Adresse : {addr.get('full') or ' '.join(filter(None, [addr.get('street'), addr.get('postal_code'), addr.get('city')]))}")
    if c.get("map_url"):
        out.append(f"- Plan : {c['map_url']}")
    for s in content.get("social", []):
        out.append(f"- {s['platform']} : {s['url']}")
    out += ["", "## Horaires", ""]
    for d in content.get("opening_hours", []):
        slots = "fermé" if d.get("closed") else " et ".join(f"{s['open']}–{s['close']}" for s in d.get("slots", []))
        out.append(f"- {d['day'].capitalize()} : {slots}")
    if content.get("opening_hours_notes"):
        out.append(f"\n_{content['opening_hours_notes']}_")
    if content.get("services"):
        out += ["", "## Services", ""]
        for s in content["services"]:
            out.append(f"- **{s['name']}**" + (f" : {s['description']}" if s.get("description") else ""))
    for page in content.get("pages", []):
        out += ["", f"## Page : {page['title']} ({page['url']})", ""]
        for sec in page.get("sections", []):
            if sec.get("heading"):
                out.append(f"### {sec['heading']}")
            out += [sec.get("text", ""), ""]
    out += ["", "## Images", ""]
    for img in content.get("images", []):
        mark = "✓" if img.get("keep") else "✗"
        out.append(f"- {mark} `{img['file']}` ({img['role']}) {img.get('caption') or ''} — {img.get('description') or ''}")
    for m in content.get("menus", []):
        out += ["", f"## Carte : {m['title']}" + (f" ({m['source']})" if m.get("source") else ""), ""]
        for sec in m.get("sections", []):
            if sec.get("name"):
                out.append(f"### {sec['name']}")
            for it in sec.get("items", []):
                extra = " · ".join(filter(None, [it.get("size"), it.get("price")]))
                out.append(f"- {it['name']}" + (f" — {it['description']}" if it.get("description") else "")
                           + (f" : {extra}" if extra else ""))
        if m.get("notes"):
            out.append(f"\n_{m['notes']}_")
    g = content.get("google_reviews")
    if g:
        out += ["", f"## Avis Google : {g.get('rating')}/5 ({g.get('count')} avis) — {g.get('maps_url', '')}", ""]
        for r in g.get("reviews", []):
            out.append(f"- {'★' * int(r.get('rating') or 0)} {r['author']} ({r.get('date', '')}) : « {r['text']} »")
    if content.get("legal"):
        out += ["", "## Mentions légales", ""] + [f"- {x}" for x in content["legal"]]
    if content.get("other_facts"):
        out += ["", "## Autres informations", ""] + [f"- {f['label']} : {f['value']}" for f in content["other_facts"]]
    if content.get("uncertain"):
        out += ["", "## Points incertains", ""] + [f"- {x}" for x in content["uncertain"]]
    return "\n".join(out) + "\n"


async def run_scanner(settings: Settings, log=print) -> tuple[dict, list[AgentRun]]:
    crawl = json.loads((settings.raw_dir / "crawl.json").read_text(encoding="utf-8"))

    # 1. Images : doublons et miniatures (Python), puis descriptions (petits agents en parallèle)
    infos = analyze_images(settings.raw_dir)
    dups = sum(1 for i in infos if i["duplicate_of"])
    log(f"  · {len(infos)} images, dont {dups} doublon(s) repéré(s) par Python ; description des autres :")
    await describe_images(infos, crawl, settings, log=log)
    runs = [i.pop("_run") for i in infos if "_run" in i]
    runs += [r for i in infos for r in i.pop("_runs_extra", [])]

    # 2. L'agent Scanner reçoit tout en texte dans sa consigne
    run = await run_agent(
        provider=settings.provider,
        name="scanner",
        system_prompt=SYSTEM_PROMPT,
        prompt=PROMPT_TEMPLATE.format(url=settings.url, pages=_pages_block(settings.raw_dir),
                                      crawl=_crawl_block(crawl), images=_images_block(infos, crawl)),
        cwd=settings.out_dir,
        tools=["Read", "Grep"],             # lecture seule
        model=settings.model,
        log_dir=settings.out_dir / "logs",
        output_schema=CONTENT_SCHEMA,
        effort="medium",
        max_turns=20,
        max_budget_usd=settings.max_budget_usd,
        log=log,
    )
    runs.append(run)
    if not isinstance(run.structured, dict):
        raise RuntimeError(f"Le Scanner n'a pas rendu de JSON valide. Dernier message : {run.text[:500]}")

    content = run.structured
    images_dir = settings.raw_dir / "images"
    content["images"] = [i for i in content.get("images", []) if (images_dir / i["file"]).exists()]
    content["source_url"] = settings.url

    # 3. Garde-fou : tout texte introuvable sur l'ancien site est retiré (Python, pas l'IA)
    removed = ground_content(content, settings.raw_dir)
    if removed:
        log(f"  ✂ {len(removed)} élément(s) retiré(s) car absents de l'ancien site :")
        for r in removed:
            log(f"     - {r[:120]}")
    content["removed_by_checks"] = removed
    emit("content_ready", business=content.get("business", {}), contact=content.get("contact", {}),
         hours=content.get("opening_hours", []), pages=len(content.get("pages", [])),
         images_kept=sum(1 for i in content.get("images", []) if i.get("keep")),
         images_total=len(content.get("images", [])), services=len(content.get("services", [])),
         menu_items=sum(len(sec.get("items", [])) for m in content.get("menus", []) for sec in m.get("sections", [])),
         removed=removed)

    settings.content_json.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
    settings.content_md.write_text(render_markdown(content), encoding="utf-8")
    return content, runs


def load_content(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
