"""Étape 3 : l'agent VÉRIFICATEUR.

Entrée  : l'ancien site (raw/), content.json, le nouveau site (site/)
Sortie  : une liste de problèmes (JSON validé), enregistrée dans reports/round-N.json

Il travaille en deux couches :
    1. les contrôles automatiques de checks.py (coordonnées, horaires, images...) ;
    2. un agent Claude qui relit tout avec jugement : textes oubliés, infos déformées,
       affirmations inventées, pages manquantes.

Point clé : il compare avec l'ANCIEN SITE (raw/), pas seulement avec content.json.
Ainsi, une erreur du Scanner (un oubli dans content.json) peut aussi être rattrapée.
Il est en lecture seule : il signale, c'est le Builder qui corrige.
"""

from __future__ import annotations

import json
from pathlib import Path

from bs4 import BeautifulSoup

from ..checks import run_checks
from ..config import Settings
from ..live.events import emit
from .base import AgentRun, run_agent

ISSUES_SCHEMA: dict = {
    "type": "object",
    "required": ["summary", "issues"],
    "properties": {
        "summary": {"type": "string"},
        "issues": {"type": "array", "items": {
            "type": "object",
            "required": ["severity", "category", "description"],
            "properties": {
                "severity": {"type": "string", "enum": ["blocking", "major", "minor"]},
                "category": {"type": "string"},     # coordonnées, horaires, texte, image, invention...
                "description": {"type": "string"},
                "location": {"type": "string"},     # fichier / section du nouveau site
                "evidence": {"type": "string"},     # ce que dit l'ancien site (citation)
                "fix": {"type": "string"},          # correction attendue
            }}},
    },
}

SYSTEM_PROMPT = """Tu es l'agent VÉRIFICATEUR de ReCode : un contrôleur qualité exigeant et \
précis. Un autre agent a construit un nouveau site pour un commerce, à partir de son ancien site \
(LA référence) via un fichier de données (content.json). Attention : content.json a été écrit \
par une IA et peut lui-même contenir des erreurs. La seule vérité, c'est l'ancien site.

Tu dois trouver, en citant des preuves :
1. OUBLIS : toute information de l'ancien site absente du nouveau (textes, horaires, \
coordonnées, réseaux sociaux, mentions légales, TVA, photos importantes et leurs légendes, pages).
2. ERREURS : toute information déformée (heure, jour, numéro, adresse, nom, légende associée à la \
mauvaise photo, étiquette fausse comme "Raison sociale" sur un simple nom commercial).
3. INVENTIONS : tout FAIT sur le commerce absent de l'ancien site : services, produits, \
spécialités, adjectifs élogieux ("passionné", "artisan", "qualité"), avis, chiffres, années \
d'expérience, livraison, labels, présentation de l'activité rédigée à partir des légendes des \
photos. Lis chaque phrase du nouveau site et demande-toi : « l'ancien site dit-il cela ? ».
4. Mention de l'agence qui a fait l'ancien site (old_site_credit) : interdite sur le nouveau.
5. Doublons gênants (même info répétée côte à côte) et problèmes graves (lien cassé entre pages, \
page vide).

Juge l'INFORMATION, pas la forme. Le but est un site MEILLEUR que l'ancien, pas une copie : \
une information présentée autrement est une amélioration, pas un oubli. Exemple : une carte \
de restaurant qui était une image et qui devient une liste HTML avec les mêmes articles et les \
mêmes prix, c'est mieux ; ne demande JAMAIS de remettre l'image. Un oubli, c'est une \
information (un plat, un prix, un horaire...) absente du nouveau site sous toutes ses formes. \
Le texte lu dans les images de l'ancien site est fourni plus bas : sers-t'en pour vérifier \
les cartes et les prix.

Les avis Google (champ google_reviews de content.json) viennent de l'API officielle de Google : \
ils sont autorisés même s'ils ne sont pas sur l'ancien site. Vérifie seulement que chaque avis \
affiché correspond MOT POUR MOT à google_reviews (texte, auteur, note) et que la note moyenne et \
le nombre d'avis sont exacts ; un avis modifié ou inventé est "blocking". \
Les infos du champ merchant_facts de content.json ont été confirmées par le commerçant lui-même \
(via le chat de retouches) : elles sont autorisées même si l'ancien site ne les contient pas.

Ce qui est PERMIS et ne doit pas être signalé : les fonctions ajoutées (boutons d'appel, carte, \
itinéraire, statut ouvert/fermé, galerie, barre d'appel mobile), une mise en page plus riche, \
et les titres, boutons ou accroches neutres qui n'affirment rien sur le commerce ("Nos \
réalisations", "Nous trouver", "Une question ? Appelez-nous").

Sévérité : "blocking" = information fausse ou inventée, coordonnée manquante, crédit de \
l'ancienne agence ; "major" = oubli d'un contenu réel ; "minor" = détail. Ne signale pas les \
goûts de design. Ne signale rien que tu ne peux pas prouver. Si tout est conforme, liste vide.
"""

PROMPT_TEMPLATE = """Vérifie le nouveau site (tour {round}). Tout est ci-dessous ; utilise Read ou \
Grep seulement pour un détail précis (ex. raw/pages/*.html pour l'ancienne mise en page).

=== ANCIEN SITE (référence) : texte des pages ===
{old}

=== ANCIEN SITE : texte lu dans les images (cartes, tarifs, affiches) ===
{image_texts}

=== content.json (données intermédiaires, peuvent contenir des erreurs) ===
{content}

=== NOUVEAU SITE : texte visible, liens et images de chaque page ===
{new}

=== NOUVEAU SITE : script.js ===
{js}

Contrôles automatiques déjà faits (inutile de les répéter, mais tu peux les compléter) :
{auto}

Méthode : (1) pour chaque information de l'ancien site, cherche-la dans le nouveau ; \
(2) pour chaque phrase du nouveau site, vérifie qu'elle est permise ou prouvée par l'ancien. \
Rends ta liste de problèmes selon le schéma imposé.
"""


def _image_texts_block(raw_dir: Path) -> str:
    f = raw_dir / "image_texts.json"
    if not f.exists():
        return "(aucun)"
    texts = json.loads(f.read_text(encoding="utf-8"))
    return "\n\n".join(f"--- image {k} ---\n{v}" for k, v in texts.items()) or "(aucun)"


def _old_block(raw_dir: Path) -> str:
    return "\n\n".join(f"--- {p.name} ---\n{p.read_text(encoding='utf-8', errors='replace')}"
                       for p in sorted((raw_dir / "pages").glob("*.txt")))


def _new_block(site_dir: Path) -> str:
    """Résumé compact du nouveau site : 10 fois moins de tokens que le HTML brut."""
    out = []
    for p in sorted(site_dir.glob("*.html")):
        soup = BeautifulSoup(p.read_text(encoding="utf-8", errors="replace"), "html.parser")
        title = soup.title.get_text(strip=True) if soup.title else ""
        for t in soup(["script", "style", "noscript", "svg"]):
            t.decompose()
        text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
        links = sorted({a.get("href", "") for a in soup.find_all("a") if a.get("href")})
        imgs = [f"{i.get('src')} | alt={i.get('alt', '')}" for i in soup.find_all("img")]
        out.append(f"--- {p.name} (title: {title}) ---\n{text}\n\nLiens : {links}\nImages :\n"
                   + "\n".join(imgs))
    return "\n\n".join(out)


async def verify(settings: Settings, content: dict, round_no: int, log=print) -> tuple[dict, list[AgentRun]]:
    """Vérification texte (agent + contrôles) et, si possible, visuelle (captures), EN PARALLÈLE."""
    import asyncio
    from .. import visual

    tasks = [_verify_text(settings, content, round_no, log)]
    use_visual = settings.visual and visual.available()
    if settings.visual and not use_visual and round_no == 1:
        log("  ⚠ Vérification visuelle désactivée : Playwright n'est pas installé "
            "(pip install -e \".[visual]\" puis playwright install chromium).")
    if use_visual:
        tasks.append(visual.visual_review(settings, content, round_no, ISSUES_SCHEMA, log=log))
    results = await asyncio.gather(*tasks, return_exceptions=True)
    report, run = results[0] if not isinstance(results[0], BaseException) else (_raise(results[0]))
    runs = [run]
    if use_visual:
        if isinstance(results[1], BaseException):
            log(f"  ! Vérification visuelle impossible : {results[1]}")
        else:
            vis_issues, vrun = results[1]
            runs.append(vrun)
            report["issues"] += vis_issues
            report["visual_issues"] = len(vis_issues)
            log(f"  · vérification visuelle : {len(vis_issues)} défaut(s) d'affichage")
            (settings.reports_dir / f"round-{round_no}.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report, runs


def _raise(e: BaseException):
    raise e


async def _verify_text(settings: Settings, content: dict, round_no: int, log=print) -> tuple[dict, AgentRun]:
    auto = run_checks(content, settings.site_dir, settings.raw_dir)
    log(f"  ✓ contrôles automatiques : {len(auto)} problème(s)")
    emit("auto_checks", round=round_no, issues=auto)
    auto_txt = "\n".join(f"- [{i['severity']}] {i['description']}" for i in auto) or "(aucun)"

    run = await run_agent(
        provider=settings.provider,
        name=f"verifier-{round_no}",
        system_prompt=SYSTEM_PROMPT,
        prompt=PROMPT_TEMPLATE.format(
            round=round_no, auto=auto_txt, old=_old_block(settings.raw_dir), image_texts=_image_texts_block(settings.raw_dir),
            content=json.dumps({k: v for k, v in content.items() if k != "removed_by_checks"},
                               ensure_ascii=False, indent=1),
            new=_new_block(settings.site_dir),
            js=(settings.site_dir / "script.js").read_text(encoding="utf-8")
            if (settings.site_dir / "script.js").exists() else "(absent)"),
        cwd=settings.out_dir,
        tools=["Read", "Grep"],              # lecture seule
        max_turns=20,
        model=settings.model,
        log_dir=settings.out_dir / "logs",
        output_schema=ISSUES_SCHEMA,
        effort="high",
        max_budget_usd=settings.max_budget_usd,
        log=log,
    )
    agent_out = run.structured if isinstance(run.structured, dict) else {
        "summary": f"(réponse non structurée) {run.text[:300]}", "issues": []}
    for i in agent_out.get("issues", []):
        i["source"] = "agent vérificateur"

    report = {
        "round": round_no,
        "summary": agent_out.get("summary", ""),
        "issues": auto + agent_out.get("issues", []),
        "cost_usd": run.cost_usd,
        "tokens": {"input": run.input_tokens, "output": run.output_tokens},
    }
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    (settings.reports_dir / f"round-{round_no}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report, run
