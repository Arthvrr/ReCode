"""Étape 2 : l'agent BUILDER.

Entrée  : content.json (et les images retenues, copiées dans site/assets/img/)
Sortie  : site/ : index.html, autres pages, styles.css, script.js

Il ne voit PAS l'ancien site : uniquement les données du Scanner. C'est voulu :
ça l'empêche de recopier une vieille mise en page, et ça garantit que tout ce
qui est dans le nouveau site passe par content.json, qu'on peut vérifier.

Il est appelé de deux façons :
    - build()  : première construction du site ;
    - fix()    : correction, avec la liste des problèmes trouvés par le Vérificateur.

Son seul droit d'écriture est le dossier site/ (garde-fou du fichier base.py).
"""

from __future__ import annotations

import json
import shutil

from ..config import Settings
from .base import AgentRun, run_agent

TOOLS = ["Read", "Write", "Edit", "Glob", "Grep"]

SYSTEM_PROMPT = """Tu es l'agent BUILDER de ReCode, un excellent développeur front-end et \
designer web. Tu crées le nouveau site d'un petit commerce local à partir d'un fichier de \
données (content.json). Le résultat sera montré au commerçant pour lui donner envie d'acheter \
la refonte : il doit être beau, moderne, chaleureux, parfait sur téléphone, et IRRÉPROCHABLE \
sur l'exactitude. Une seule information fausse sur son commerce, et il ne l'achètera pas.

Technique :
- HTML5 sémantique, un fichier CSS (styles.css) et un fichier JS (script.js), sans framework ni \
étape de build. Tu peux utiliser Google Fonts. Pas d'autres dépendances externes.
- Mobile d'abord (responsive), menu adapté au téléphone, images avec loading="lazy", textes alt \
issus des descriptions, bon contraste, balises meta (title, description, viewport).
- Ajoute <meta name="robots" content="noindex, nofollow"> : c'est un aperçu privé.
- Données structurées JSON-LD schema.org (LocalBusiness ou type plus précis) à partir des \
seules données fournies.
- Les images sont dans site/assets/img/ ; chemins relatifs (assets/img/<fichier>). Aucune autre \
image (pas d'image en ligne, pas de banque d'images). Les icônes en SVG dessinées dans le code \
sont permises.
- Structure de pages : reprends les pages de l'ancien site (même rôle, noms de fichiers en \
kebab-case, index.html pour l'accueil).

Contenu : TOUT ce qui est dans content.json doit apparaître (textes, horaires, coordonnées, \
réseaux sociaux, mentions légales, TVA, banque, images keep=true avec leur légende), et \
chaque information une seule fois par page à un endroit logique : pas le même numéro écrit \
sous deux formats côte à côte, pas les horaires répétés en tableau ET en texte brut.

Ce que tu PEUX ajouter pour enrichir le site (et c'est bienvenu si c'est pertinent) :
- des fonctions utiles : boutons d'appel (tel:), e-mail (mailto:), itinéraire, carte Google \
Maps intégrée (iframe https://www.google.com/maps?q=<adresse encodée>&output=embed), statut \
« ouvert / fermé maintenant » calculé depuis les horaires, galerie avec agrandissement, \
bouton « revenir en haut », barre d'appel fixe sur mobile, animations légères ;
- une mise en page plus riche : sections, cartes, mise en avant des photos, page bien rythmée ;
- FAIRE MIEUX que l'ancien site dans la présentation. En particulier, une carte, un menu ou \
une liste de prix ("menus") s'affiche en vrai texte HTML : catégories, articles, descriptions, \
prix alignés, navigation rapide entre catégories (ancres ou onglets), lisible sur téléphone. \
Jamais en image ni en PDF. C'est l'un des plus gros gains pour un restaurant ou un salon.
- des titres de section, boutons et phrases d'accroche NEUTRES qui n'affirment rien sur le \
commerce : "Nos réalisations", "Nous trouver", "Passez nous voir", "Une question ? Appelez-nous".

Ce que tu ne dois JAMAIS ajouter : un nouveau FAIT sur le commerce. Pas de services, produits \
ou spécialités qui ne sont pas dans content.json ; pas d'adjectifs élogieux ("passionné", \
"artisan", "qualité", "fraîcheur garantie") ; pas d'avis clients, prix, chiffres, années \
d'expérience, livraison, labels, histoire du commerce ; pas de description de l'activité \
fabriquée à partir des légendes des photos. Si content.json n'a pas de texte de présentation, \
n'en écris pas : laisse les photos, les légendes et les coordonnées parler.
Ne mentionne JAMAIS l'agence qui a créé l'ancien site (champ old_site_credit) : ce n'est pas \
elle qui a fait le nouveau.
"""

BUILD_PROMPT = """Construis le nouveau site du commerce décrit par les données ci-dessous.

=== content.json ===
{content}

Images retenues, déjà copiées dans site/assets/img/ : {images}

Écris tous les fichiers dans le dossier site/ (site/index.html, site/styles.css, \
site/script.js, et les autres pages). Écris chaque fichier en une fois avec Write ; n'utilise \
Read que si tu as vraiment besoin de revoir un fichier. Termine par un court résumé.
"""

FIX_PROMPT = """Le Vérificateur a comparé ton site aux données et à l'ancien site, et a trouvé \
ces problèmes (tour {round}) :

{issues}

Voici le contenu actuel des fichiers du site (inutile de les relire avec Read) :

{files}

Corrige TOUS ces problèmes avec l'outil Edit (modifications ciblées, old_string recopié \
exactement depuis le contenu ci-dessus). Ne casse pas ce qui fonctionne et ne change pas le \
design sans raison. Si tu penses qu'un problème est une erreur du Vérificateur, laisse le site \
tel quel et explique pourquoi dans ton résumé final.
"""


def _site_files_block(site_dir) -> str:
    out = []
    for p in sorted(site_dir.rglob("*")):
        if p.is_file() and p.suffix in {".html", ".css", ".js"}:
            out.append(f"--- {p.relative_to(site_dir.parent)} ---\n{p.read_text(encoding='utf-8', errors='replace')}")
    return "\n\n".join(out)


def prepare_assets(settings: Settings, content: dict) -> list[str]:
    """Copie les images retenues par le Scanner dans site/assets/img/ (pas d'IA ici)."""
    dest = settings.site_dir / "assets" / "img"
    dest.mkdir(parents=True, exist_ok=True)
    kept = []
    for img in content.get("images", []):
        if img.get("keep"):
            src = settings.raw_dir / "images" / img["file"]
            if src.exists():
                shutil.copy2(src, dest / img["file"])
                kept.append(img["file"])
    return kept


async def build(settings: Settings, content: dict, log=print) -> AgentRun:
    kept = prepare_assets(settings, content)
    return await run_agent(
        provider=settings.provider,
        name="builder",
        system_prompt=SYSTEM_PROMPT,
        prompt=BUILD_PROMPT.format(content=json.dumps(
                                       {k: v for k, v in content.items() if k != "removed_by_checks"},
                                       ensure_ascii=False, indent=1),
                                   images=", ".join(kept) or "(aucune)"),
        cwd=settings.out_dir,
        tools=TOOLS,
        writable_dir=settings.site_dir,
        model=settings.model,
        log_dir=settings.out_dir / "logs",
        effort="high",
        max_turns=60,
        max_budget_usd=settings.max_budget_usd,
        log=log,
    )


async def fix(settings: Settings, issues: list[dict], round_no: int, log=print) -> AgentRun:
    issues_txt = "\n".join(
        f"{i}. [{x.get('severity', '?')}/{x.get('category', '?')}] {x.get('description', '')}"
        + (f"\n   Où : {x['location']}" if x.get("location") else "")
        + (f"\n   Correction attendue : {x['fix']}" if x.get("fix") else "")
        for i, x in enumerate(issues, 1)
    )
    return await run_agent(
        provider=settings.provider,
        name=f"builder-fix-{round_no}",
        system_prompt=SYSTEM_PROMPT,
        prompt=FIX_PROMPT.format(round=round_no, issues=issues_txt or json.dumps(issues, ensure_ascii=False),
                                 files=_site_files_block(settings.site_dir)),
        cwd=settings.out_dir,
        tools=TOOLS,
        writable_dir=settings.site_dir,
        model=settings.model,
        log_dir=settings.out_dir / "logs",
        effort="high",
        max_turns=50,
        max_budget_usd=settings.max_budget_usd,
        log=log,
    )
