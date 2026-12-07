"""Réglages centraux de ReCode.

Tout ce qui peut varier d'un lancement à l'autre est regroupé ici,
pour que le reste du code ne contienne pas de « nombres magiques ».
"""

from __future__ import annotations

import os
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

# Fournisseur d'IA et modèle utilisés par défaut par les trois agents.
DEFAULT_PROVIDER = "claude"
DEFAULT_MODELS = {
    "claude": "claude-opus-5-5",     # clé : ANTHROPIC_API_KEY
    "gemini": "gemini-3.8-flash",    # clé : GEMINI_API_KEY
}

# Prix en $ par million de tokens (entrée, entrée servie par le cache, sortie).
# Sert à afficher le coût des agents Gemini (Claude, lui, renvoie son coût exact).
# Source : https://ai.google.dev/pricing (tarifs de lancement valables jusqu'au 31/12/2026,
# puis doublés en 2027 : à mettre à jour).
PRICES_PER_MTOK = {
    "gemini-3.8-flash": (0.75, 0.075, 3.75),
}


# Mode --flex (Gemini seulement) : niveau « Flex », 50 % moins cher, réponses plus lentes.
# https://ai.google.dev/gemini-api/docs/flex-inference
# Désactivé par défaut. --flex le règle par une variable d'environnement, pour que tous les
# agents le voient sans changer leur code.
FLEX_DISCOUNT = 0.5
# Les retouches du chat sont interactives : jamais en Flex (tu attends la réponse devant l'écran).
INTERACTIVE: ContextVar[bool] = ContextVar("recode_interactive", default=False)


def flex_mode() -> bool:
    return (not INTERACTIVE.get()) and os.environ.get("RECODE_FLEX", "").lower() in ("1", "true", "oui", "yes")


@dataclass
class Settings:
    url: str                       # URL de l'ancien site
    out_dir: Path                  # dossier de travail pour ce site (output/<domaine>)
    provider: str = DEFAULT_PROVIDER
    model: str = DEFAULT_MODELS[DEFAULT_PROVIDER]
    max_pages: int = 40            # garde-fou du crawler
    max_images: int = 150          # garde-fou du crawler
    max_rounds: int = 3            # tours max de la boucle vérification -> correction
    max_budget_usd: float | None = None  # plafond de dépense par agent (optionnel)
    reviews: bool = False                # ajouter les avis Google (API Places, clé GOOGLE_PLACES_API_KEY)
    visual: bool = True                  # vérification visuelle (captures Playwright), si installé
    design: str | None = None            # direction artistique forcée (sinon choisie selon le domaine)

    # Chemins dérivés : un seul endroit pour savoir « où est quoi ».
    @property
    def raw_dir(self) -> Path:
        """Sortie brute du crawler (HTML, textes, images)."""
        return self.out_dir / "raw"

    @property
    def content_json(self) -> Path:
        """Données structurées produites par l'agent Scanner."""
        return self.out_dir / "content.json"

    @property
    def content_md(self) -> Path:
        """Même contenu, en Markdown lisible par un humain."""
        return self.out_dir / "content.md"

    @property
    def site_dir(self) -> Path:
        """Le nouveau site produit par l'agent Builder."""
        return self.out_dir / "site"

    @property
    def reports_dir(self) -> Path:
        """Rapports du Vérificateur, un par tour."""
        return self.out_dir / "reports"
