"""Vérifications automatiques (du code, PAS de l'IA) utilisées par le Vérificateur.

Pourquoi en plus de l'agent ? Certaines choses se vérifient mieux avec du code :
un numéro de téléphone est présent ou ne l'est pas, une image existe ou non.
Ces contrôles sont gratuits, instantanés et ne se trompent jamais. L'agent
Vérificateur s'occupe de ce qui demande du jugement (textes, cohérence, invention).

Chaque problème est un dict : {severity, category, description, location, fix, source}.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote, urlparse

from bs4 import BeautifulSoup

PHONE_RE = re.compile(r"(?:\+|00)?\d[\d\s./()\-]{7,}\d")
EMAIL_RE = re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+")
TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
ALLOWED_EXTERNAL = ("fonts.googleapis.com", "fonts.gstatic.com", "schema.org", "www.w3.org",
                    "google.com/maps", "maps.google", "goo.gl/maps", "maps.app.goo.gl",
                    "openstreetmap.org", "wa.me")


def _issue(severity: str, category: str, description: str, location: str = "", fix: str = "") -> dict:
    return {"severity": severity, "category": category, "description": description,
            "location": location, "fix": fix, "source": "contrôle automatique"}


def normalize_phone(s: str) -> str:
    """'+32 71 16 62 84', '071/16 62 84', '071-16 62 84' -> '071166284'."""
    d = re.sub(r"\D", "", s)
    if d.startswith("0032"):
        d = "0" + d[4:]
    elif d.startswith("32") and len(d) in (10, 11):
        d = "0" + d[2:]
    return d


def _site_files(site_dir: Path) -> dict[str, str]:
    files = {}
    for p in site_dir.rglob("*"):
        if p.is_file() and p.suffix.lower() in {".html", ".css", ".js"}:
            files[str(p.relative_to(site_dir))] = p.read_text(encoding="utf-8", errors="replace")
    return files


def _visible_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    return " ".join(soup.get_text(" ").split())


def run_checks(content: dict, site_dir: Path, raw_dir: Path) -> list[dict]:
    issues: list[dict] = []
    files = _site_files(site_dir)
    htmls = {k: v for k, v in files.items() if k.endswith(".html")}

    if "index.html" not in htmls:
        return [_issue("blocking", "structure", "Le site n'a pas de index.html.", "site/",
                       "Créer site/index.html (page d'accueil).")]

    everything = "\n".join(files.values())                       # HTML + CSS + JS bruts
    visible = "\n".join(_visible_text(h) for h in htmls.values())
    hrefs = " ".join(unquote(m) for m in re.findall(r'href=["\']([^"\']+)', everything))
    # Texte de l'ancien site : la référence pour détecter les inventions.
    old_text = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                         for p in (raw_dir / "pages").glob("*.html"))
    old_digits = {normalize_phone(m) for m in PHONE_RE.findall(old_text)}

    for name, html in htmls.items():
        if 'name="viewport"' not in html:
            issues.append(_issue("major", "mobile", "Balise meta viewport absente (site pas adapté au mobile).",
                                 name, 'Ajouter <meta name="viewport" content="width=device-width, initial-scale=1">.'))

    # --- Téléphones : chacun doit être présent (texte ou lien tel:)
    contact = content.get("contact", {})
    for phone in contact.get("phones", []):
        n = normalize_phone(phone)
        visible_n = normalize_phone(visible)
        if n and n not in visible_n:
            issues.append(_issue("blocking", "coordonnées", f"Le téléphone « {phone} » n'apparaît pas sur le site.",
                                 fix=f"Afficher le numéro {phone} (avec un lien tel:)."))
        elif n and n not in normalize_phone(hrefs):
            issues.append(_issue("minor", "coordonnées", f"Le téléphone « {phone} » n'est pas cliquable.",
                                 fix="Ajouter un lien tel: autour du numéro."))

    # --- Numéros présents sur le nouveau site mais pas sur l'ancien : inventés ?
    known = {normalize_phone(p) for p in contact.get("phones", [])} | old_digits
    known |= {normalize_phone(str(f.get("value", ""))) for f in content.get("other_facts", [])}
    facts = " ".join(f.get("text", "") for f in content.get("merchant_facts", []))  # confirmées par le commerçant
    known |= {normalize_phone(m) for m in PHONE_RE.findall(facts)}
    for k in ("vat_number", "bank_account"):
        if content.get("business", {}).get(k):
            known.add(normalize_phone(content["business"][k]))
    for m in set(PHONE_RE.findall(visible)):
        n = normalize_phone(m)
        if 9 <= len(n) <= 12 and n.startswith("0") and not any(n in k or k in n for k in known if len(k) >= 8):
            issues.append(_issue("major", "invention", f"Le numéro « {m.strip()} » n'existe pas sur l'ancien site.",
                                 fix="Retirer ce numéro ou le remplacer par un numéro de content.json."))

    # --- E-mails
    for email in contact.get("emails", []):
        if email.lower() not in everything.lower():
            issues.append(_issue("blocking", "coordonnées", f"L'e-mail « {email} » n'apparaît pas sur le site.",
                                 fix=f"Afficher {email} avec un lien mailto:."))
    known_emails = {e.lower() for e in contact.get("emails", [])} | {e.lower() for e in EMAIL_RE.findall(old_text)} | {e.lower() for e in EMAIL_RE.findall(facts)}
    for e in set(EMAIL_RE.findall(visible + hrefs)):
        e = e.rstrip(".").lower()
        if e not in known_emails and not e.endswith((".png", ".jpg", ".webp")):
            issues.append(_issue("blocking", "invention", f"L'e-mail « {e} » n'existe pas sur l'ancien site.",
                                 fix="Retirer cet e-mail."))

    # --- Adresse
    addr = contact.get("address", {}) or {}
    for key in ("postal_code", "city", "street"):
        val = (addr.get(key) or "").strip()
        if val and val.lower() not in visible.lower():
            # la rue peut être écrite "Chaussée de Namur 122" ou "Chaussée de Namur, 122"
            words = [w for w in re.split(r"[\s,]+", val.lower()) if len(w) > 2]
            if not all(w in visible.lower() for w in words):
                issues.append(_issue("blocking", "coordonnées", f"Adresse : « {val} » n'apparaît pas sur le site.",
                                     fix=f"Afficher l'adresse complète : {addr.get('full') or val}."))

    # --- Horaires : chaque heure doit figurer quelque part (HTML ou JS)
    low = everything.lower()
    for day in content.get("opening_hours", []):
        if day.get("day", "").lower() not in low:
            issues.append(_issue("major", "horaires", f"Le jour « {day.get('day')} » n'apparaît pas dans les horaires."))
        for slot in day.get("slots", []):
            for t in (slot.get("open", ""), slot.get("close", "")):
                m = TIME_RE.match(t.strip())
                if not m:
                    continue
                h, mn = int(m.group(1)), m.group(2)
                forms = {f"{h}:{mn}", f"{h:02d}:{mn}", f"{h}h{mn}", f"{h} h {mn}", f"{h}h {mn}"}
                if mn == "00":
                    forms |= {f"{h}h", f"{h} h", f"{h:02d}h"}
                if not any(f in low for f in forms):
                    issues.append(_issue("major", "horaires",
                                         f"L'heure {t} ({day.get('day')}) n'apparaît nulle part sur le site.",
                                         fix="Vérifier les horaires par rapport à content.json."))

    # --- Images : celles référencées doivent exister ; celles retenues doivent être utilisées
    refs = set(re.findall(r'(?:src|href|data-src|data-full)=["\']([^"\']+\.(?:jpe?g|png|gif|webp|svg|avif|ico))',
                          everything, re.I))
    refs |= set(re.findall(r"url\(\s*['\"]?([^'\")]+\.(?:jpe?g|png|gif|webp|svg|avif))", everything, re.I))
    refs |= set(re.findall(r"['\"]((?:\./)?assets/[^'\"]+\.(?:jpe?g|png|gif|webp|svg|avif))['\"]", everything, re.I))
    for ref in refs:
        if ref.startswith(("http://", "https://", "//")):
            issues.append(_issue("major", "images", f"Image chargée depuis Internet : {ref}",
                                 fix="Utiliser uniquement les images de assets/img/."))
            continue
        path = unquote(ref.split("?")[0]).lstrip("./")
        candidates = [site_dir / path] + [site_dir / Path(k).parent / path for k in files]
        if not any(c.exists() for c in candidates):
            issues.append(_issue("blocking", "images", f"Image introuvable : {ref}", fix="Corriger le chemin."))
    used = {Path(unquote(r)).name for r in refs}
    for img in content.get("images", []):
        if img.get("keep") and img["file"] not in used:
            issues.append(_issue("major", "images", f"Image retenue mais non utilisée : {img['file']} "
                                 f"({img.get('role')}, {img.get('caption') or img.get('description') or ''})",
                                 fix=f"Intégrer assets/img/{img['file']} sur le site."))

    # --- Liens externes : réseaux sociaux de l'ancien site uniquement
    known_urls = {s["url"].rstrip("/").lower() for s in content.get("social", [])}
    if contact.get("map_url"):
        known_urls.add(contact["map_url"].rstrip("/").lower())
    known_hosts = {urlparse(u).netloc for u in known_urls}
    for href in set(re.findall(r'href=["\'](https?://[^"\']+)', everything)):
        h = href.rstrip("/").lower()
        if h in known_urls or h.replace("://www.", "://") in {u.replace("://www.", "://") for u in known_urls}:
            continue
        if any(a in h for a in ALLOWED_EXTERNAL) or urlparse(h).netloc in known_hosts:
            continue
        if h not in old_text.lower():
            issues.append(_issue("major", "invention", f"Lien externe absent de l'ancien site : {href}",
                                 fix="Retirer ce lien ou utiliser une URL présente dans content.json."))

    issues += check_old_credit(content, site_dir)

    for s in content.get("social", []):
        if s["url"].rstrip("/").lower() not in low:
            issues.append(_issue("major", "réseaux sociaux", f"Lien {s['platform']} absent : {s['url']}",
                                 fix=f"Ajouter le lien {s['url']}."))
    return issues


# ---------------------------------------------------------------------------
# Ancrage de content.json dans l'ancien site
# ---------------------------------------------------------------------------
# Leçon du premier lancement : le Scanner avait écrit une « description » du
# commerce qui n'existait pas sur l'ancien site, et toute la chaîne l'a crue.
# Règle : chaque texte de content.json doit se retrouver MOT POUR MOT dans
# l'ancien site. Sinon, Python le retire, avant que le Builder ne le voie.

def _norm_text(s: str) -> str:
    s = s.lower().replace("’", "'").replace("–", "-").replace("—", "-").replace(" ", " ")
    s = re.sub(r"[^\w@.'/-]+", " ", s)   # garde lettres, chiffres et quelques signes
    return " ".join(s.split())


def old_site_text(raw_dir: Path) -> str:
    """Tout le texte de l'ancien site (pages + textes alternatifs + JSON-LD), normalisé."""
    parts = [p.read_text(encoding="utf-8", errors="replace") for p in (raw_dir / "pages").glob("*.txt")]
    crawl = raw_dir / "crawl.json"
    if crawl.exists():
        import json
        data = json.loads(crawl.read_text(encoding="utf-8"))
        parts += [i.get("alt", "") for i in data.get("images", [])]
        parts += [p.get("title", "") + " " + p.get("meta_description", "") for p in data.get("pages", [])]
        parts.append(json.dumps(data.get("json_ld", []), ensure_ascii=False))
    # Texte lu DANS les images (cartes, tarifs...) : il fait partie de l'ancien site.
    texts = raw_dir / "image_texts.json"
    if texts.exists():
        import json
        parts += list(json.loads(texts.read_text(encoding="utf-8")).values())
    return _norm_text("\n".join(parts))


def is_grounded(text: str, corpus: str, min_words: int = 3) -> bool:
    """Vrai si `text` figure dans l'ancien site (phrase par phrase, mot pour mot)."""
    t = _norm_text(text)
    if not t:
        return True
    if t in corpus:
        return True
    # Texte long : on accepte s'il est fait de morceaux qui existent tous.
    chunks = [c for c in re.split(r"[\n.!?;:/]+|\s-\s", text) if len(c.split()) >= min_words]
    return bool(chunks) and all(_norm_text(c) in corpus for c in chunks)


def ground_content(content: dict, raw_dir: Path) -> list[str]:
    """Retire de content.json les textes absents de l'ancien site. Renvoie ce qui a été retiré."""
    corpus = old_site_text(raw_dir)
    removed: list[str] = []

    b = content.get("business", {})
    for key in ("tagline", "description", "legal_name"):
        if b.get(key) and not is_grounded(b[key], corpus, min_words=1):
            removed.append(f"business.{key} : {b.pop(key)}")
    if content.get("opening_hours_notes") and not is_grounded(content["opening_hours_notes"], corpus):
        removed.append(f"opening_hours_notes : {content.pop('opening_hours_notes')}")

    for key in ("services", "other_facts"):
        kept = []
        for item in content.get(key, []):
            quote = item.get("source_quote", "")
            if quote and is_grounded(quote, corpus, min_words=1):
                kept.append(item)
            else:
                removed.append(f"{key} : {item.get('name') or item.get('label')} (citation introuvable : {quote!r})")
        content[key] = kept

    for page in content.get("pages", []):
        for sec in page.get("sections", []):
            lines = [ln for ln in sec.get("text", "").split("\n")]
            good = [ln for ln in lines if is_grounded(ln, corpus)]
            if len(good) != len(lines):
                removed += [f"page {page.get('url')} : {ln}" for ln in lines if ln not in good]
                sec["text"] = "\n".join(good)
        page["sections"] = [s for s in page.get("sections", []) if s.get("text", "").strip()]

    # Cartes et tarifs : chaque article et chaque prix doivent exister sur l'ancien site
    # (dans une page ou dans le texte lu dans une image).
    for m in content.get("menus", []):
        for sec in m.get("sections", []):
            kept = []
            for it in sec.get("items", []):
                if not is_grounded(it.get("name", ""), corpus, min_words=1):
                    # Souvent, l'IA complète le nom : « Chaudfontaine (Eau plate/gazeuse) ».
                    # Si le nom principal (sans parenthèses) existe, on garde l'article, sans l'ajout.
                    core = re.sub(r"\s*\([^)]*\)", "", it.get("name", "")).strip()
                    if core and core != it.get("name") and is_grounded(core, corpus, min_words=1):
                        removed.append(f"carte « {m.get('title')} » : précision retirée de « {it['name']} »")
                        it["name"] = core
                    else:
                        removed.append(f"carte « {m.get('title')} » : {it.get('name')} (introuvable)")
                        continue
                for key in ("description", "price", "size"):
                    if it.get(key) and not is_grounded(it[key], corpus, min_words=1):
                        removed.append(f"carte « {m.get('title')} » : {key} de {it['name']} : {it.pop(key)}")
                kept.append(it)
            sec["items"] = kept
        m["sections"] = [sec for sec in m.get("sections", []) if sec.get("items")]
    content["menus"] = [m for m in content.get("menus", []) if m.get("sections")]
    if not content["menus"]:
        content.pop("menus")

    for img in content.get("images", []):
        if img.get("caption") and not is_grounded(img["caption"], corpus, min_words=1):
            removed.append(f"légende de {img['file']} : {img.pop('caption')}")

    # Même numéro écrit de deux façons ("071-16 62 84" et "071/16 62 84") : on n'en garde qu'un.
    phones, seen = [], set()
    for p in content.get("contact", {}).get("phones", []):
        if normalize_phone(p) not in seen:
            seen.add(normalize_phone(p))
            phones.append(p)
    if "contact" in content:
        content["contact"]["phones"] = phones
    return removed


def check_old_credit(content: dict, site_dir: Path) -> list[dict]:
    """Le crédit de l'ancienne agence web ne doit pas apparaître sur le nouveau site."""
    credit = (content.get("old_site_credit") or "").strip()
    if not credit:
        return []
    visible = " ".join(_visible_text(p.read_text(encoding="utf-8", errors="replace"))
                       for p in site_dir.glob("*.html")).lower()
    if credit.lower() in visible:
        return [_issue("blocking", "invention", f"Le crédit de l'ancienne agence web (« {credit} ») "
                       "apparaît sur le nouveau site : ce n'est pas elle qui l'a fait.",
                       fix=f"Retirer toute mention de {credit} (pied de page compris).")]
    return []
