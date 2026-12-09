"""E-mail de prospection au commerçant : rempli par du code, SANS IA.

Pourquoi pas d'IA ici ? Le texte est le tien, il ne change presque pas d'un
commerce à l'autre : un simple modèle avec des trous ({nom_commerce}, {site_url}...)
suffit. C'est gratuit, instantané, et le mail dit exactement ce que tu veux.

Le modèle par défaut est recode/templates/email_prospection.txt. Pour le
personnaliser, copie-le à la racine du projet sous le nom email_template.txt :
c'est alors ta version qui est utilisée.

Réglages (dans .env) :
    RECODE_SITE_URL   adresse du site publié, ex. https://arthvrr.github.io/{slug}/
    RECODE_REGION     ex. Villers-la-Ville
    RECODE_SIGNATURE  ex. Arthur
    RECODE_PHONE      ton numéro (optionnel, ajouté au mail)
    SMTP_USER, SMTP_PASSWORD (mot de passe d'application Gmail), SMTP_HOST, SMTP_PORT
"""

from __future__ import annotations

import json
import os
import re
import smtplib
import time
from email.message import EmailMessage
from pathlib import Path

DEFAULT_TEMPLATE = Path(__file__).parent / "templates" / "email_prospection.txt"
EMAIL_RX = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


class _Keep(dict):
    """Laisse {inconnu} tel quel au lieu de planter."""
    def __missing__(self, key):
        return "{" + key + "}"


def template_text() -> str:
    custom = Path("email_template.txt")
    return (custom if custom.exists() else DEFAULT_TEMPLATE).read_text(encoding="utf-8")


def published_url(out_dir: Path | None) -> str | None:
    """Adresse GitHub Pages si le site a été publié avec --publish."""
    p = out_dir / "published.json" if out_dir else None
    return json.loads(p.read_text(encoding="utf-8")).get("url") if p and p.exists() else None


def attachments(out_dir: Path) -> list[Path]:
    """Captures du nouveau site à joindre au mail (faites à la fin du lancement)."""
    d = out_dir / "apercu"
    if not d.exists():
        return []
    # L'accueil d'abord (ordinateur puis téléphone), puis les autres pages.
    order = {"apercu-index.jpg": 0, "apercu-index-telephone.jpg": 1}
    return sorted(d.glob("apercu-*.jpg"), key=lambda f: (order.get(f.name, 2), f.name))


def build_email(content: dict, slug: str, out_dir: Path | None = None) -> dict:
    """Renvoie {"to", "subject", "body"} prêt à relire et à envoyer."""
    b, c = content.get("business", {}), content.get("contact", {})
    emails = c.get("emails", [])
    to = emails[0] if emails else ""
    domain = re.sub(r"^https?://(www\.)?", "", content.get("source_url", "")).strip("/")
    site_url = published_url(out_dir) or \
        os.environ.get("RECODE_SITE_URL", "[lien vers le nouveau site]").replace("{slug}", slug)
    phone = os.environ.get("RECODE_PHONE", "")
    values = _Keep(
        nom_commerce=b.get("name", "votre commerce"),
        salutation="Bonjour,",
        region=os.environ.get("RECODE_REGION", (c.get("address") or {}).get("city", "")),
        site_url=site_url,
        domaine=domain,
        phrase_email=f", tout en gardant votre adresse e-mail {to}" if to else "",
        phrase_tel=f" au {phone}" if phone else "",
        paragraphe_perso="",
        signature=os.environ.get("RECODE_SIGNATURE", "Arthur"),
    )
    text = template_text().format_map(values)
    subject, body = "", text
    first, _, rest = text.partition("\n")
    if first.lower().startswith("objet"):
        subject, body = first.split(":", 1)[1].strip(), rest
    body = re.sub(r"\n{3,}", "\n\n", body).strip() + "\n"     # paragraphe vide -> pas de trou
    return {"to": to, "subject": subject, "body": body}


def smtp_ready() -> bool:
    return bool(os.environ.get("SMTP_USER") and os.environ.get("SMTP_PASSWORD"))


def send_email(to: str, subject: str, body: str, out_dir: Path, force: bool = False,
               attach: bool = True) -> dict:
    """Envoie le mail (SMTP, Gmail par défaut), avec les captures en pièces jointes,
    et le note dans email_sent.json."""
    if not EMAIL_RX.match(to or ""):
        raise ValueError(f"Adresse e-mail invalide : {to!r}")
    log = out_dir / "email_sent.json"
    if log.exists() and not force:
        prev = json.loads(log.read_text(encoding="utf-8"))
        raise RuntimeError(f"Déjà envoyé à {prev['to']} le {prev['date']} : pas de double envoi.")
    if not smtp_ready():
        raise RuntimeError("SMTP_USER et SMTP_PASSWORD manquent dans .env.")
    user = os.environ["SMTP_USER"]
    msg = EmailMessage()
    msg["From"] = os.environ.get("SMTP_FROM", user)
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    files = attachments(out_dir) if attach else []
    for f in files:
        msg.add_attachment(f.read_bytes(), maintype="image", subtype="jpeg", filename=f.name)
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    with smtplib.SMTP_SSL(host, port, timeout=30) as s:
        s.login(user, os.environ["SMTP_PASSWORD"])
        s.send_message(msg)
    info = {"to": to, "subject": subject, "date": time.strftime("%d/%m/%Y %H:%M"),
            "attachments": [f.name for f in files]}
    log.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    return info
