"""Point d'entrée en ligne de commande : `recode <url>`.

Exemples :
    recode https://www.linspiration.be
    recode https://www.linspiration.be --start-at build      # rejoue à partir du Builder
    recode https://www.linspiration.be --push                # + repo GitHub privé
    recode https://www.linspiration.be --provider gemini --flex   # 50 % moins cher, plus lent
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

from .design import DIRECTIONS
from .config import DEFAULT_MODELS, DEFAULT_PROVIDER, Settings
from .orchestrator import STEPS, run_pipeline


def _load_dotenv(path: Path = Path(".env")) -> None:
    """Lit un fichier .env minimal (CLE=valeur) sans dépendance externe."""
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                v = v.split(" #")[0].strip().strip('"').strip("'")   # retire un commentaire en fin de ligne
                if v and not v.endswith("..."):                         # ignore les valeurs d'exemple
                    os.environ.setdefault(k.strip(), v)


def site_slug(url: str) -> str:
    host = urlparse(url if "://" in url else "https://" + url).netloc.lower().removeprefix("www.")
    return re.sub(r"[^a-z0-9]+", "-", host).strip("-")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="recode", description="Refait automatiquement le site d'un petit commerce.")
    p.add_argument("url", nargs="?", help="URL de l'ancien site, ex. https://www.linspiration.be")
    p.add_argument("--out", type=Path, default=Path("output"), help="dossier de sortie (défaut : ./output)")
    p.add_argument("--provider", choices=sorted(DEFAULT_MODELS), default=None,
                   help=f"fournisseur d'IA des agents (défaut : {DEFAULT_PROVIDER})")
    p.add_argument("--model", default=None,
                   help="modèle (défaut : " + ", ".join(f"{k} → {v}" for k, v in DEFAULT_MODELS.items()) + ")")
    p.add_argument("--max-pages", type=int, default=40)
    p.add_argument("--max-rounds", type=int, default=3, help="tours max vérification -> correction")
    p.add_argument("--max-budget", type=float, default=None, help="plafond en $ par agent")
    p.add_argument("--reviews", action="store_true",
                   help="ajouter les avis Google du commerce (clé GOOGLE_PLACES_API_KEY dans .env)")
    p.add_argument("--no-visual", action="store_true",
                   help="désactiver la vérification visuelle (captures d'écran + agent qui les regarde)")
    p.add_argument("--design", choices=list(DIRECTIONS), default=None,
                   help="forcer une direction artistique (sinon : une différente par site)")
    p.add_argument("--flex", action="store_true",
                   help="mode économique (Gemini) : niveau Flex, 50 %% moins cher, chaque réponse prend "
                        "1 à 15 min au lieu de quelques secondes ; idéal la nuit")
    p.add_argument("--start-at", choices=STEPS, default="crawl",
                   help="reprendre à une étape (réutilise les fichiers déjà produits)")
    p.add_argument("--push", action="store_true", help="pousser le site dans un repo GitHub privé (via gh)")
    p.add_argument("--publish", action="store_true",
                   help="feu vert : publier le site DÉJÀ généré sur un repo public + GitHub Pages "
                        "(sans relancer les agents ; relance-le après des retouches pour mettre à jour)")
    p.add_argument("--yes", action="store_true", help="avec --publish : ne pas demander de confirmation")
    p.add_argument("--suivi", action="store_true",
                   help="ouvrir seulement le suivi des commerces (sans URL)")
    p.add_argument("--live", action="store_true", help="ouvrir le tableau de bord dans le navigateur et le garder ouvert à la fin "
                        "(sans --live, il tourne quand même : son adresse s'affiche au lancement)")
    p.add_argument("--show", action="store_true",
                   help="revoir le dernier lancement de ce site dans le tableau de bord (sans rien relancer)")
    p.add_argument("--port", type=int, default=8765, help="port du tableau de bord (défaut : 8765)")
    args = p.parse_args(argv)

    _load_dotenv()
    if args.suivi:
        return _suivi(args.out, args.port)
    if not args.url:
        p.error("indique l'URL de l'ancien site (ou --suivi pour le suivi des commerces)")
    if args.flex:
        if args.provider != "gemini":
            print("✗ --flex n'existe qu'avec --provider gemini. (Anthropic a aussi une remise de 50 %, "
                  "mais seulement en traitement différé de requêtes isolées, pas pour des agents qui "
                  "dialoguent avec leurs outils.)", file=sys.stderr)
            return 2
        os.environ["RECODE_FLEX"] = "1"
    url = args.url if "://" in args.url else "https://" + args.url
    slug = site_slug(url)
    if args.provider is None:
        # --show : on reprend l'IA du lancement d'origine (pour que les retouches utilisent la même).
        last = args.out / slug / "summary.json"
        prev = json.loads(last.read_text(encoding="utf-8")) if args.show and last.exists() else {}
        args.provider = prev.get("provider", DEFAULT_PROVIDER)
        args.model = args.model or prev.get("model")
    key = {"claude": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}[args.provider]
    if not args.show and not os.environ.get(key) and not (args.provider == "gemini" and os.environ.get("GOOGLE_API_KEY")):
        print(f"⚠ {key} n'est pas défini (fichier .env ou export). Les agents risquent d'échouer.",
              file=sys.stderr)
    settings = Settings(url=url, out_dir=(args.out / slug).resolve(), provider=args.provider,
                        model=args.model or DEFAULT_MODELS[args.provider],
                        max_pages=args.max_pages, max_rounds=args.max_rounds,
                        max_budget_usd=args.max_budget, design=args.design,
                        reviews=args.reviews, visual=not args.no_visual)

    if args.show:
        return _show(settings, args.port)
    if args.publish:
        return _publish(settings, args.yes)

    # Le tableau de bord tourne TOUJOURS : avec --live il s'ouvre tout seul, sinon tu peux
    # ouvrir son adresse quand tu veux pendant le lancement.
    import threading
    from .config import flex_mode
    from .live.events import start_bus
    from .live.server import serve
    settings.out_dir.mkdir(parents=True, exist_ok=True)
    chat_ready = threading.Event()     # le chat de retouches s'ouvre quand le site est fini
    dashboard = serve(start_bus(settings.out_dir), settings.out_dir, port=args.port, open_browser=args.live,
                      settings=settings, chat_ready=chat_ready)
    print(f"Tableau de bord : {dashboard}" + ("" if args.live else "  (ouvre ce lien quand tu veux)"))

    print(f"ReCode → {url}\nIA : {settings.provider} ({settings.model})"
          + (" — mode économique Flex (-50 %, réponses plus lentes)" if flex_mode() and settings.provider == "gemini" else "")
          + f"\nDossier de travail : {settings.out_dir}")
    try:
        summary = asyncio.run(run_pipeline(settings, start_at=args.start_at))
    except KeyboardInterrupt:
        print("\nInterrompu.")
        return 130
    except Exception as e:  # message clair plutôt qu'une trace illisible
        print(f"\n✗ Erreur : {e}", file=sys.stderr)
        msg = str(e)
        if any(k in msg for k in ("402", "RESOURCE_EXHAUSTED", "credit balance", "billing", "quota")):
            print("  → Crédits ou quota de l'API épuisés. Le travail déjà fait est gardé dans "
                  f"{settings.out_dir}.\n  → Après recharge (ou avec l'autre fournisseur), reprends où tu "
                  "en étais, par exemple : --start-at verify", file=sys.stderr)
        if args.live:
            chat_ready.set()
            _keep_alive(dashboard)
        return 1

    t = summary["tokens"]
    cost = (f"coût ≈ ${summary['total_cost_usd']}, " if summary["total_cost_usd"] else "") + \
        f"{t['input']:,} tokens lus ({t['cached']:,} en cache) / {t['output']:,} écrits"
    print(f"\n✔ Terminé en {summary['duration_min']} min, {cost}")
    print(f"  Site : {settings.site_dir}/index.html")
    print(f"  Rapport : {settings.out_dir}/REPORT.md")

    if args.push:
        from .publish import push_private_repo
        repo = push_private_repo(settings.site_dir, f"recode-{slug}", url)
        print(f"  Repo GitHub privé : {repo}")
    if args.live:
        chat_ready.set()
        print("  Retouches : utilise le chat en bas du tableau de bord.")
        _keep_alive(dashboard)
    else:
        print(f"  Revoir le tableau de bord (et retoucher le site par chat) : recode {args.url} --show")
    return 0


def _keep_alive(url: str) -> None:
    """Le tableau de bord reste consultable après la fin du lancement."""
    import time
    print(f"\nLe tableau de bord reste ouvert sur {url} (Ctrl+C pour quitter).")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print()


def _publish(settings: Settings, yes: bool) -> int:
    from .publish import publish_pages, repo_name_for
    first = not (settings.out_dir / "published.json").exists()
    if first and not yes:
        print(f"Le site sera PUBLIC sur GitHub (repo « {repo_name_for(settings.url)} » + GitHub Pages) : "
              "toute personne qui a le lien pourra le voir (il reste invisible dans Google).")
        if input("Publier ? [o/N] ").strip().lower() not in ("o", "oui", "y", "yes"):
            print("Rien n'a été publié.")
            return 1
    try:
        info = publish_pages(settings.out_dir, settings.url)
    except Exception as e:
        print(f"✗ Publication impossible : {e}", file=sys.stderr)
        return 1
    print(("✔ Publié" if first else "✔ Mis à jour") + f" : {info['url']}\n  Repo : {info['repo']}")
    if first:
        print("  GitHub Pages met 1 à 2 minutes à mettre le site en ligne. Le lien est déjà dans le mail du tableau de bord.")
    return 0


def _suivi(out: Path, port: int) -> int:
    """Le suivi des commerces seul (sans lancement ni site)."""
    from .live.events import EventBus
    from .live.server import serve
    out.mkdir(parents=True, exist_ok=True)
    url = serve(EventBus(), out.resolve(), port=port, suivi_only=True) + "suivi"
    print(f"Suivi des commerces : {url}")
    _keep_alive(url)
    return 0


def _show(settings: Settings, port: int) -> int:
    """Rejoue un lancement passé ; le chat de retouches y est disponible."""
    from .live.events import load_bus
    from .live.server import serve
    if not (settings.out_dir / "events.jsonl").exists():
        print(f"Aucun lancement enregistré dans {settings.out_dir} : lance d'abord recode avec --live.",
              file=sys.stderr)
        return 1
    import threading
    ready = threading.Event(); ready.set()
    url = serve(load_bus(settings.out_dir), settings.out_dir, port=port, settings=settings, chat_ready=ready)
    print(f"Revoir le lancement (et retoucher le site par chat) : {url}")
    _keep_alive(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
