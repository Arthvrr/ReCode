"""Préparation des images (du code, pas de l'IA), puis description par l'IA.

Pourquoi ce module ? Au premier lancement, l'agent Scanner ouvrait chaque photo
en pleine taille DANS sa conversation. Or un agent renvoie toute sa conversation
au modèle à chaque tour : 18 photos × 28 tours = des millions de tokens.

Nouvelle méthode, bien moins chère, sans perte de qualité :
    1. Python repère les doublons (même fichier, ou même photo en plusieurs tailles)
       et garde la plus grande version.            -> gratuit
    2. Python fabrique une miniature (800 px) de chaque image unique. -> gratuit
    3. Un petit agent par image, avec une conversation de 2 tours seulement,
       décrit la photo. Ces agents tournent en parallèle.
    4. Si l'image contient beaucoup de texte (une carte de restaurant, une liste de
       prix...), un 2e petit agent la TRANSCRIT mot pour mot, sur une version plus
       grande pour bien lire les prix. Le texte rejoint ensuite l'ancien site
       (raw/image_texts.json) : le Scanner peut s'en servir et l'ancrage l'accepte.
    5. Le Scanner reçoit uniquement les descriptions et transcriptions (du texte).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from .live.events import emit

THUMB_SIZE = 800
HD_SIZE = 2000        # pour transcrire le texte d'une image (prix lisibles)
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}


def _ahash(img: Image.Image) -> int:
    """« Empreinte visuelle » : deux tailles d'une même photo ont presque la même."""
    small = img.convert("L").resize((8, 8))
    px = list(small.tobytes())
    avg = sum(px) / len(px)
    return sum(1 << i for i, p in enumerate(px) if p > avg)


def _flatten(im: Image.Image) -> Image.Image:
    """Image en RGB sur fond BLANC (un PNG transparent deviendrait noir : texte illisible)."""
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.split()[-1])
        return bg
    return im.convert("RGB")


def make_hd(raw_dir: Path, file: str) -> str:
    """Version grande (2000 px) d'une image, pour la transcription. Renvoie son chemin relatif."""
    src = raw_dir / "images" / file
    dst = raw_dir / "thumbs" / (Path(file).stem + "_hd.jpg")
    with Image.open(src) as im:
        hd = _flatten(im)
        hd.thumbnail((HD_SIZE, HD_SIZE))
        hd.save(dst, "JPEG", quality=88)
    return str(dst.relative_to(raw_dir.parent))


def analyze_images(raw_dir: Path) -> list[dict]:
    """Inventaire des images : taille, doublons, miniature. Renvoie une liste de dicts."""
    img_dir, thumb_dir = raw_dir / "images", raw_dir / "thumbs"
    thumb_dir.mkdir(parents=True, exist_ok=True)
    infos = []
    for path in sorted(img_dir.iterdir()):
        info = {"file": path.name, "bytes": path.stat().st_size, "duplicate_of": None, "thumb": None}
        if path.suffix.lower() in PHOTO_EXT:
            try:
                with Image.open(path) as im:
                    info.update(width=im.width, height=im.height, ahash=_ahash(im),
                                md5=hashlib.md5(path.read_bytes()).hexdigest())
                    thumb = _flatten(im)
                    thumb.thumbnail((THUMB_SIZE, THUMB_SIZE))
                    tpath = thumb_dir / (path.stem + ".jpg")
                    thumb.save(tpath, "JPEG", quality=80)
                    info["thumb"] = str(tpath.relative_to(raw_dir.parent))
            except (UnidentifiedImageError, OSError):
                pass
        infos.append(info)

    # Doublons : même contenu exact, ou même empreinte visuelle et même format (ratio).
    by_size = sorted((i for i in infos if "ahash" in i), key=lambda i: -(i["width"] * i["height"]))
    kept: list[dict] = []
    for info in by_size:
        for k in kept:
            same_ratio = abs(info["width"] / info["height"] - k["width"] / k["height"]) < 0.03
            close = bin(info["ahash"] ^ k["ahash"]).count("1") <= 4
            if info["md5"] == k["md5"] or (same_ratio and close and min(info["width"], info["height"]) > 64):
                info["duplicate_of"] = k["file"]
                break
        else:
            kept.append(info)
    for i in infos:
        i.pop("ahash", None)
        i.pop("md5", None)
    emit("images_analyzed", images=[{k: i.get(k) for k in ("file", "width", "height", "bytes",
                                                          "duplicate_of", "thumb")} for i in infos])
    return infos


DESCRIBE_PROMPT = """Ouvre l'image {thumb} avec l'outil Read, puis décris-la.
Contexte donné par l'ancien site : {context}
Réponds selon le schéma : une description factuelle en français de ce qu'on voit (1 à 2 phrases, \
utilisable comme texte alternatif), le type d'image, et si elle est exploitable sur un site moderne.
Si l'image contient du texte (menu, carte, tarifs, affiche...), kind = "text-image" et recopie \
ce texte dans visible_text."""

TRANSCRIBE_PROMPT = """Ouvre l'image {hd} avec l'outil Read. Elle contient du texte (par exemple \
une carte de restaurant ou une liste de prix). Recopie TOUT le texte visible, mot pour mot, \
ligne par ligne, dans l'ordre de lecture : titres, noms, descriptions, quantités, prix. \
Garde les prix exactement comme écrits (ex. "4,50"). N'ajoute rien, ne traduis rien, ne corrige \
rien. Si un mot est illisible, écris [illisible]."""

TRANSCRIBE_SCHEMA = {
    "type": "object", "required": ["transcript"],
    "properties": {"transcript": {"type": "string"}},
}

DESCRIBE_SCHEMA = {
    "type": "object",
    "required": ["description", "kind", "usable"],
    "properties": {
        "description": {"type": "string"},
        "kind": {"type": "string", "enum": ["photo", "logo", "icon", "illustration", "decorative", "text-image"]},
        "usable": {"type": "boolean"},       # false : floue, minuscule, pixel de suivi...
        "visible_text": {"type": "string"},  # texte écrit DANS l'image, s'il y en a
    },
}


async def describe_images(infos: list[dict], crawl: dict, settings, log=print, concurrency: int = 4) -> None:
    """Fait décrire chaque image unique par un petit agent (en parallèle). Modifie `infos`."""
    from .agents.base import run_agent  # import local pour éviter un import circulaire

    context_by_file = {i.get("file"): i for i in crawl.get("images", [])}
    todo = [i for i in infos if i["thumb"] and not i["duplicate_of"] and min(i["width"], i["height"]) >= 48]
    sem = asyncio.Semaphore(concurrency)
    done = 0

    async def one(info: dict) -> None:
        nonlocal done
        c = context_by_file.get(info["file"], {})
        ctx = f"contexte={c.get('context', '?')}, alt={c.get('alt') or '(aucun)'}, pages={c.get('found_on', [])}"
        async with sem:
            try:
                run = await run_agent(
                    provider=settings.provider, name=f"image-{Path(info['file']).stem}",
                    system_prompt="Tu décris des images de sites web de petits commerces, de façon factuelle.",
                    prompt=DESCRIBE_PROMPT.format(thumb=info["thumb"], context=ctx),
                    cwd=settings.out_dir, tools=["Read"], model=settings.model,
                    log_dir=settings.out_dir / "logs" / "images", output_schema=DESCRIBE_SCHEMA,
                    effort="low", max_turns=4, log=lambda *a: None)
            except Exception as e:  # une image ratée ne doit pas tout arrêter
                log(f"    ! {info['file']} : {e}")
                return
        if isinstance(run.structured, dict):
            info.update(run.structured)
        info["_run"] = run
        # Beaucoup de texte dans l'image ? On le fait transcrire en entier, en grand.
        if info.get("kind") == "text-image" or len(info.get("visible_text") or "") > 80:
            try:
                hd = make_hd(settings.raw_dir, info["file"])
                async with sem:
                    tr = await run_agent(
                        provider=settings.provider, name=f"image-{Path(info['file']).stem}-texte",
                        system_prompt="Tu transcris fidèlement le texte présent dans des images.",
                        prompt=TRANSCRIBE_PROMPT.format(hd=hd), cwd=settings.out_dir, tools=["Read"],
                        model=settings.model, log_dir=settings.out_dir / "logs" / "images",
                        output_schema=TRANSCRIBE_SCHEMA, effort="low", max_turns=4, log=lambda *a: None)
                info["_runs_extra"] = [tr]
                if isinstance(tr.structured, dict) and tr.structured.get("transcript"):
                    info["transcript"] = tr.structured["transcript"]
            except Exception as e:
                log(f"    ! transcription de {info['file']} : {e}")
        done += 1
        emit("image_described", file=info["file"], description=info.get("description", ""),
             kind=info.get("kind"), usable=info.get("usable"), transcript=info.get("transcript", ""))
        extra = f" (texte transcrit : {len(info['transcript'])} caractères)" if info.get("transcript") else ""
        log(f"    · [{done}/{len(todo)}] {info['file']} : {str(info.get('description', ''))[:70]}{extra}")

    await asyncio.gather(*(one(i) for i in todo))

    # Le texte des images fait désormais partie de « l'ancien site » (pour l'ancrage).
    texts = {i["file"]: i.get("transcript") or i.get("visible_text") for i in infos
             if i.get("transcript") or i.get("visible_text")}
    (settings.raw_dir / "image_texts.json").write_text(json.dumps(texts, ensure_ascii=False, indent=1),
                                                     encoding="utf-8")
