"""Avis Google du commerce, via l'API officielle Google Places (du code, pas de l'IA).

Pourquoi pas un agent qui « va voir sur Google » ? Copier les avis depuis Google
Maps est interdit par les conditions de Google. L'API officielle, elle, renvoie
proprement la note moyenne, le nombre d'avis et jusqu'à 5 avis (avec leur auteur).
C'est fiable et vérifiable : aucune IA ne touche au texte des avis.

Deux appels :
    1. « Text Search » : on cherche « nom + adresse » pour trouver la fiche Google.
       On vérifie que le code postal correspond (pour ne pas prendre un homonyme).
    2. « Place Details » : on demande la note et les avis de cette fiche.

Résultat : raw/reviews.json, et un champ "google_reviews" dans content.json.
Règles d'affichage de Google : mention « Google », nom de l'auteur (avec lien).
Clé : GOOGLE_PLACES_API_KEY dans .env.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import requests

API = "https://places.googleapis.com/v1"
MIN_STARS = 4          # on met en avant les avis 4 et 5 étoiles qui ont un texte
MAX_SHOWN = 5


class ReviewsError(Exception):
    pass


def _headers(key: str, fields: str) -> dict:
    return {"X-Goog-Api-Key": key, "X-Goog-FieldMask": fields, "Content-Type": "application/json"}


def find_place(content: dict, key: str) -> dict:
    """Trouve la fiche Google du commerce. Lève ReviewsError si rien de sûr."""
    b, addr = content.get("business", {}), (content.get("contact", {}).get("address") or {})
    full = addr.get("full") or " ".join(filter(None, [addr.get("street"), addr.get("postal_code"), addr.get("city")]))
    query = f"{b.get('name', '')} {full}".strip()
    if not b.get("name"):
        raise ReviewsError("nom du commerce inconnu")
    r = requests.post(f"{API}/places:searchText", timeout=20,
                      headers=_headers(key, "places.id,places.displayName,places.formattedAddress"),
                      json={"textQuery": query, "languageCode": "fr"})
    if r.status_code != 200:
        raise ReviewsError(f"recherche Google refusée ({r.status_code}) : {r.text[:200]}")
    places = r.json().get("places", [])
    postal = re.sub(r"\D", "", addr.get("postal_code") or "") or (re.findall(r"\b\d{4,5}\b", full) or [""])[0]
    for p in places:
        if not postal or postal in p.get("formattedAddress", ""):
            return p
    raise ReviewsError(f"aucune fiche Google sûre pour « {query} » (code postal différent)")


def fetch_reviews(content: dict, raw_dir: Path, key: str | None = None) -> dict:
    """Récupère note + avis, les enregistre dans raw/reviews.json et les renvoie."""
    key = key or os.environ.get("GOOGLE_PLACES_API_KEY")
    if not key:
        raise ReviewsError("GOOGLE_PLACES_API_KEY manque dans .env")
    place = find_place(content, key)
    r = requests.get(f"{API}/places/{place['id']}", timeout=20, params={"languageCode": "fr"},
                     headers=_headers(key, "displayName,formattedAddress,rating,userRatingCount,googleMapsUri,reviews"))
    if r.status_code != 200:
        raise ReviewsError(f"détails Google refusés ({r.status_code}) : {r.text[:200]}")
    d = r.json()
    reviews = []
    for rv in d.get("reviews", []):
        text = (rv.get("originalText") or rv.get("text") or {}).get("text", "").strip()  # les vrais mots de l'auteur
        if not text or (rv.get("rating") or 0) < MIN_STARS:
            continue
        author = rv.get("authorAttribution", {})
        reviews.append({"author": author.get("displayName", ""), "author_url": author.get("uri", ""),
                        "rating": rv.get("rating"), "text": text,
                        "date": rv.get("relativePublishTimeDescription", ""),
                        "publish_time": rv.get("publishTime", "")})
    data = {
        "source": "Google (API Places)",
        "place_name": (d.get("displayName") or {}).get("text", ""),
        "address": d.get("formattedAddress", ""),
        "rating": d.get("rating"), "count": d.get("userRatingCount"),
        "maps_url": d.get("googleMapsUri", ""),
        "reviews": reviews[:MAX_SHOWN],
        "fetched_at": time.strftime("%Y-%m-%d"),
    }
    (raw_dir / "reviews.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data
