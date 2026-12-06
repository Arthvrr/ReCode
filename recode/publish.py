"""Optionnel : pousser le site généré dans un nouveau repo GitHub PRIVÉ.

Utilise la commande `gh` (GitHub CLI), qui doit être installée et connectée
(`brew install gh` puis `gh auth login`). Le repo reste privé : la mise en ligne
publique (GitHub Pages) se fera plus tard, une fois le commerçant d'accord,
car les textes et les photos lui appartiennent.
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
