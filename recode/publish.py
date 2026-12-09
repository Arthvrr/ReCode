"""Mettre le site généré sur GitHub.

Deux façons, avec la commande `gh` (GitHub CLI : `brew install gh` puis `gh auth login`) :
    --push     : repo PRIVÉ, juste pour garder le code (rien n'est en ligne) ;
    --publish  : TON FEU VERT. Repo PUBLIC au nom du commerce (ex. restaurant-au-tracteur)
                 + GitHub Pages : le site est en ligne sur https://<toi>.github.io/<nom>/,
                 et ce lien est mis automatiquement dans le mail au commerçant.
                 Sur le plan gratuit de GitHub, Pages n'existe que pour les repos publics.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def _run(cmd: list[str], cwd: Path) -> str:
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Échec de `{' '.join(cmd)}` :\n{res.stderr.strip()}")
    return res.stdout.strip()


def push_private_repo(site_dir: Path, repo_name: str, source_url: str) -> str:
    if shutil.which("gh") is None:
        raise RuntimeError("La commande `gh` est introuvable. Installe-la : brew install gh && gh auth login")
    if not (site_dir / ".git").exists():
        _run(["git", "init", "-b", "main"], site_dir)
    _run(["git", "add", "-A"], site_dir)
    status = _run(["git", "status", "--porcelain"], site_dir)
    if status:
        _run(["git", "commit", "-m", f"Refonte générée par ReCode à partir de {source_url}"], site_dir)
    remotes = _run(["git", "remote"], site_dir)
    if "origin" in remotes.split():
        _run(["git", "push", "origin", "main"], site_dir)
    else:
        _run(["gh", "repo", "create", repo_name, "--private", "--source", ".", "--push",
              "--description", f"Proposition de refonte de {source_url} (ReCode)"], site_dir)
    return _run(["gh", "repo", "view", repo_name, "--json", "url", "-q", ".url"], site_dir)


# ---------------------------------------------------------------- publication (feu vert)

def repo_name_for(url: str) -> str:
    """https://www.restaurant-au-tracteur.com -> restaurant-au-tracteur"""
    import re
    from urllib.parse import urlparse
    host = urlparse(url if "://" in url else "https://" + url).netloc.lower().removeprefix("www.")
    base = host.rsplit(".", 1)[0] if "." in host else host
    return re.sub(r"[^a-z0-9-]+", "-", base).strip("-")


def _sync(site_dir: Path, pub_dir: Path) -> None:
    """Copie site/ dans publication/ (en gardant son .git) : site/ reste un simple dossier."""
    pub_dir.mkdir(parents=True, exist_ok=True)
    for p in pub_dir.iterdir():
        if p.name != ".git":
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    shutil.copytree(site_dir, pub_dir, dirs_exist_ok=True)
    (pub_dir / ".nojekyll").write_text("")      # GitHub Pages sert les fichiers tels quels


def publish_pages(out_dir: Path, source_url: str) -> dict:
    """Crée (ou met à jour) le repo PUBLIC <nom-du-commerce> et active GitHub Pages.

    Première fois : repo créé, site poussé, Pages activé. Fois suivantes (après des retouches) :
    simple mise à jour du repo ; Pages republie tout seul en une minute environ.
    Le site garde sa balise noindex : il n'apparaît pas dans Google."""
    import json
    import time
    if shutil.which("gh") is None:
        raise RuntimeError("La commande `gh` est introuvable. Installe-la : brew install gh && gh auth login")
    site_dir, pub_dir = out_dir / "site", out_dir / "publication"
    if not (site_dir / "index.html").exists():
        raise RuntimeError(f"Pas de site à publier dans {site_dir} : lance d'abord recode sur ce site.")
    info_file = out_dir / "published.json"
    info = json.loads(info_file.read_text(encoding="utf-8")) if info_file.exists() else {}

    _sync(site_dir, pub_dir)
    if not (pub_dir / ".git").exists():
        _run(["git", "init", "-b", "main"], pub_dir)
    _run(["git", "add", "-A"], pub_dir)
    if _run(["git", "status", "--porcelain"], pub_dir):
        _run(["git", "commit", "-m", f"Proposition de refonte de {source_url} (ReCode)"], pub_dir)

    if info.get("repo"):                                   # déjà publié : mise à jour
        _run(["git", "push", "origin", "main"], pub_dir)
        info["updated"] = time.strftime("%Y-%m-%d %H:%M")
    else:
        name = repo_name_for(source_url)
        owner = _run(["gh", "api", "user", "-q", ".login"], pub_dir)
        _run(["gh", "repo", "create", name, "--public", "--source", ".", "--push",
              "--description", f"Proposition de refonte de {source_url} (ReCode)"], pub_dir)
        # Active GitHub Pages sur la branche main (API REST de GitHub).
        _run(["gh", "api", "-X", "POST", f"repos/{owner}/{name}/pages",
              "-f", "source[branch]=main", "-f", "source[path]=/"], pub_dir)
        info = {"repo": f"https://github.com/{owner}/{name}",
                "url": f"https://{owner.lower()}.github.io/{name}/",
                "date": time.strftime("%Y-%m-%d %H:%M")}
    info_file.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    return info
