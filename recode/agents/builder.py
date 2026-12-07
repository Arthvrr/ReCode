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

from urllib.parse import urlparse

from ..config import Settings
from ..design import design_brief
from ..live.events import emit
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

Finitions (les défauts qui trahissent un site bâclé ; vérifie-les à 375, 768 et 1280 px) :
- Rien ne doit se couper sur deux lignes par accident : liens du menu, boutons, numéros de \
téléphone, prix (white-space: nowrap, ou &nbsp; entre les groupes de chiffres). Si le menu ne \
tient pas sur une ligne, passe au menu « burger » plus tôt (par ex. sous 1100 px).
- Galeries : grille régulière (aspect-ratio fixe + object-fit: cover), pas de colonne étroite \
isolée, pas de grand vide blanc dans une carte, la dernière ligne bien remplie ou centrée.
- N'affiche jamais une image plus grande que sa taille réelle (indiquée ci-dessous) : une image \
PETITE reste petite (vignette, détail), sinon elle sera floue.
- Le texte que tu écris dans les pages est du HTML : pas de Markdown (**gras**, `code`) dans \
le site ; utilise <strong>, <em>.

Design : le site doit avoir une PERSONNALITÉ, pas l'air d'un modèle générique fait par une IA. \
Suis la direction artistique donnée (polices, mise en page, palette issue du commerce) : elle \
est différente pour chaque commerce, c'est ce qui rend chaque site unique. À éviter absolument \
(ce sont les signes d'un site « fait par une IA ») :
- les polices passe-partout (Inter, Roboto, Open Sans, Poppins, Montserrat, Lato, Arial) ;
- les dégradés violet/bleu ou arc-en-ciel, les « blobs », le verre dépoli, les halos lumineux ;
- le héros centré « gros titre + phrase + deux boutons » sur fond dégradé ;
- les grilles de 3 cartes identiques à ombre douce répétées dans chaque section ; toutes les \
sections construites pareil ; tout arrondi au même rayon ;
- les emojis comme icônes, les étoiles décoratives, « Bienvenue chez ... » comme titre.
À la place : une vraie hiérarchie typographique (contrastes de taille et de graisse), un \
rythme varié entre les sections, les photos du commerce mises en valeur (grandes, bien \
cadrées), des détails soignés (filets, petites capitales, numéros, alignements précis). \
Pense comme un directeur artistique qui crée une identité pour CE commerce-là.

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
Avis Google ("google_reviews", s'il existe) : section d'avis avec la note moyenne, le nombre \
d'avis et un lien « Voir tous les avis sur Google » (maps_url). Pour chaque avis : le texte \
EXACT (jamais modifié, raccourci seulement avec « … » s'il est très long), le prénom/nom de \
l'auteur (lien vers author_url), les étoiles et la date. Mentionne clairement « Avis Google ». \
N'invente aucun avis, n'en modifie aucun, ne présente pas la note comme autre chose.
Infos confirmées par le commerçant ("merchant_facts", s'il existe) : ce sont de vrais faits, \
utilise-les comme le reste de content.json.
Ne mentionne JAMAIS l'agence qui a créé l'ancien site (champ old_site_credit) : ce n'est pas \
elle qui a fait le nouveau.
"""

BUILD_PROMPT = """Construis le nouveau site du commerce décrit par les données ci-dessous.

=== content.json ===
{content}

Images retenues, déjà copiées dans site/assets/img/ (taille réelle en pixels) : {images}

=== DIRECTION ARTISTIQUE de CE site (obligatoire, elle le rend unique) ===
{design}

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


def _images_with_sizes(settings: Settings, files: list[str]) -> str:
    """« photo.jpg (1920×1080) » : le Builder sait quelles images sont trop petites pour être agrandies."""
    from PIL import Image
    out = []
    for f in files:
        try:
            with Image.open(settings.site_dir / "assets" / "img" / f) as im:
                w, h = im.size
            out.append(f"{f} ({w}×{h}" + (", PETITE : ne pas l'agrandir" if max(w, h) < 900 else "") + ")")
        except OSError:
            out.append(f)
    return ", ".join(out)


async def build(settings: Settings, content: dict, log=print) -> AgentRun:
    kept = prepare_assets(settings, content)
    brief, info = design_brief(urlparse(settings.url).netloc, content, settings.raw_dir, settings.design)
    (settings.out_dir / "design.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"  · direction artistique : {info['name']}"
        + (f", couleurs du {info['colors_from']} : {' '.join(info['colors'])}" if info["colors"] else ""))
    emit("design", **info)
    return await run_agent(
        provider=settings.provider,
        name="builder",
        system_prompt=SYSTEM_PROMPT,
        prompt=BUILD_PROMPT.format(content=json.dumps(
                                       {k: v for k, v in content.items() if k != "removed_by_checks"},
                                       ensure_ascii=False, indent=1),
                                   images=_images_with_sizes(settings, kept) or "(aucune)", design=brief),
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


async def fix(settings: Settings, issues: list[dict], round_no: int | str, log=print) -> AgentRun:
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
