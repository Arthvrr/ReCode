"""Direction artistique : chaque site reçoit la sienne (du code, pas de l'IA).

Pourquoi ? Sans consigne, un modèle produit toujours « le site moyen » qu'il a vu
des milliers de fois : même police, même héros centré avec deux boutons, mêmes
cartes à ombres... Tous les sites ReCode finiraient par se ressembler (« AI slop »).

Solution en deux morceaux :
    1. Une DIRECTION parmi plusieurs, très différentes (polices, mise en page,
       ambiance). Choisie à partir du nom de domaine : toujours la même pour un
       site donné, mais différente d'un site à l'autre. On peut la forcer avec
       --design <nom>.
    2. Une PALETTE tirée des vraies couleurs du commerce (son logo, sinon ses
       photos), calculée par Pillow. Le site ressemble au commerce, pas à l'IA.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image

DIRECTIONS: dict[str, dict] = {
    "editorial": {
        "nom": "Magazine éditorial",
        "polices": "titres : Instrument Serif (grands, parfois en italique) ; texte : Instrument Sans",
        "mise_en_page": "héros en deux colonnes asymétriques (texte étroit à gauche, grande photo "
                        "à droite qui déborde) ; sections numérotées (01, 02...) ; filets fins ; "
                        "beaucoup de blanc ; galerie en grille irrégulière façon magazine",
        "ambiance": "posé, élégant, typographie qui fait le design",
    },
    "affiche": {
        "nom": "Affiche de bistrot",
        "polices": "titres : Bricolage Grotesque très gras, en grand ; texte : Literata",
        "mise_en_page": "héros typographique plein écran sur une couleur unie de la palette, sans "
                        "photo derrière le texte ; bandeaux de couleur pleine qui alternent ; "
                        "informations pratiques comme sur une ardoise ; angles droits",
        "ambiance": "généreux, populaire, vivant",
    },
    "artisan": {
        "nom": "Atelier artisan",
        "polices": "titres : Young Serif ; texte : Figtree",
        "mise_en_page": "grande photo plein cadre en haut avec un bloc de texte qui la chevauche "
                        "en bas à gauche ; fond légèrement teinté (papier) ; photos avec un léger "
                        "cadre ; horaires présentés comme une étiquette",
        "ambiance": "chaleureux, fait main, proche",
    },
    "graphique": {
        "nom": "Graphique contemporain",
        "polices": "titres : Syne (gras, larges) ; texte : Karla",
        "mise_en_page": "grille stricte à 12 colonnes visible dans le rythme ; gros chiffres et "
                        "étiquettes en petites capitales ; une seule couleur d'accent franche ; "
                        "galerie en bande horizontale qui défile",
        "ambiance": "net, moderne, affirmé",
    },
    "boutique": {
        "nom": "Boutique douce",
        "polices": "titres : Cormorant Garamond (léger, grand) ; texte : Jost",
        "mise_en_page": "mise en page centrée et aérée, photos en formats hauts (portrait), "
                        "arches ou découpes douces sur une ou deux photos seulement, "
                        "petites capitales espacées pour les étiquettes",
        "ambiance": "délicat, raffiné, calme",
    },
    "neo-retro": {
        "nom": "Néo-rétro",
        "polices": "titres : Unbounded ; texte : Manrope",
        "mise_en_page": "blocs de couleur aux bords nets avec une bordure épaisse foncée et une "
                        "ombre décalée pleine (pas floue) ; titres très grands ; boutons "
                        "francs ; sections bien séparées",
        "ambiance": "joyeux, direct, qui a du caractère",
    },
    "classique": {
        "nom": "Classique de quartier",
        "polices": "titres : Libre Caslon Text ; texte : Libre Franklin",
        "mise_en_page": "en-tête façon enseigne (nom centré, filet double dessous) ; colonnes de "
                        "texte comme un journal local ; photos alignées sur une ligne de base ; "
                        "pied de page dense en informations",
        "ambiance": "fiable, intemporel, ancré dans le quartier",
    },
}


def pick_direction(domain: str, forced: str | None = None) -> str:
    if forced:
        if forced not in DIRECTIONS:
            raise ValueError(f"Direction inconnue : {forced}. Choix : {', '.join(DIRECTIONS)}")
        return forced
    h = int(hashlib.sha1(domain.encode()).hexdigest(), 16)
    return list(DIRECTIONS)[h % len(DIRECTIONS)]


def _hex(rgb) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb[:3])


def palette_from_image(path: Path, n: int = 6) -> list[str]:
    """Couleurs dominantes d'une image (sans le blanc, le noir et les gris)."""
    with Image.open(path) as im:
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, im).convert("RGB")
        im.thumbnail((200, 200))
        q = im.quantize(colors=12)
        pal = q.getpalette()
        counts = sorted(q.getcolors(), reverse=True)
    out = []
    for count, idx in counts:
        r, g, b = pal[idx * 3: idx * 3 + 3]
        mx, mn = max(r, g, b), min(r, g, b)
        if mx - mn < 30 or mx < 40 or mn > 225:   # gris, noir, blanc : pas une couleur de marque
            continue
        if any(_dist((r, g, b), c) < 60 for c in out):  # nuance trop proche d'une couleur déjà prise
            continue
        out.append((r, g, b))
        if len(out) >= n:
            break
    return [_hex(c) for c in out]


def _dist(a, b) -> float:
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def brand_palette(content: dict, raw_dir: Path) -> tuple[list[str], str]:
    """Palette du commerce : d'abord le logo, sinon les photos retenues. Renvoie (couleurs, source)."""
    images = content.get("images", [])
    logos = [i for i in images if i.get("role") == "logo"]
    others = [i for i in images if i.get("keep") and i.get("role") in ("hero", "shop", "gallery", "product")]
    for group, label in ((logos, "logo"), (others, "photos")):
        colors: list[str] = []
        for img in group[:4]:
            p = raw_dir / "images" / img["file"]
            if p.exists():
                try:
                    colors += [c for c in palette_from_image(p) if c not in colors]
                except OSError:
                    pass
        if colors:
            return colors[:6], label
    return [], ""


def design_brief(domain: str, content: dict, raw_dir: Path, forced: str | None = None) -> tuple[str, dict]:
    """Le texte donné au Builder + un petit résumé (pour le rapport et le tableau de bord)."""
    key = pick_direction(domain, forced)
    d = DIRECTIONS[key]
    colors, source = brand_palette(content, raw_dir)
    pal = (f"couleurs tirées de son {source} : {', '.join(colors)}. Construis la palette à partir "
           "d'elles (une couleur principale, un accent, des tons clairs et foncés dérivés). "
           "Vérifie le contraste du texte.") if colors else \
          "pas de couleur de marque trouvée : choisis une palette sobre qui va avec l'activité et les photos."
    brief = (f"Direction « {d['nom']} » — ambiance : {d['ambiance']}.\n"
             f"- Polices (Google Fonts) : {d['polices']}.\n"
             f"- Mise en page : {d['mise_en_page']}.\n"
             f"- Palette : {pal}")
    return brief, {"direction": key, "name": d["nom"], "colors": colors, "colors_from": source}
