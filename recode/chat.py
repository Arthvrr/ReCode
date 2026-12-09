"""Le chat de retouches du tableau de bord : petites corrections sans tout relancer.

Tu écris « mets le menu avant la galerie » dans le tableau de bord, et :
    1. on garde une copie du site actuel (pour pouvoir annuler) ;
    2. un agent « retouche » (le Builder, avec les mêmes règles) modifie seulement ce qui est
       demandé ; il n'a toujours le droit d'écrire que dans site/ ;
    3. les contrôles automatiques repassent (coordonnées, inventions, mise en page dans un vrai
       navigateur). S'il apparaît un NOUVEAU problème grave, le Builder le corrige tout de suite ;
    4. la réponse de l'agent s'affiche dans le chat, le site se recharge.

Pourquoi pas les 3 agents ? Le Scanner a déjà extrait les données et le grand Vérificateur
coûte cher : pour une retouche, le Builder + les contrôles sans IA suffisent. C'est le principe
« human-in-the-loop » : l'humain relit et corrige le travail des agents avant l'envoi.

Règle d'or inchangée : aucune information inventée. Si tu demandes d'ajouter un fait absent
de l'ancien site (« on livre à domicile »), coche « info confirmée par le commerçant » : le fait
est alors noté dans content.json (champ merchant_facts) et dans le rapport.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from .agents import builder
from .agents.base import run_agent
from .checks import check_old_credit, run_checks
from .config import INTERACTIVE, Settings
from .live.events import emit

TEXT_FILES = {".html", ".css", ".js"}

RETOUCH_RULES = """

Tu travailles maintenant en mode RETOUCHE : le site existe déjà, et la personne qui prépare la \
refonte te demande une modification précise depuis le tableau de bord. Fais UNIQUEMENT ce qui \
est demandé, avec des modifications ciblées (Edit ; Write seulement pour une nouvelle page). Ne \
change pas le reste du design. Les règles ci-dessus restent valables, en particulier : aucune \
information nouvelle sur le commerce si elle n'est ni dans content.json ni confirmée par le \
commerçant. Si on te le demande quand même, ne l'ajoute pas et explique pourquoi dans ta réponse \
(la personne peut cocher « info confirmée par le commerçant » et redemander). Si la demande est \
floue, choisis l'interprétation la plus probable et dis laquelle.
"""

RETOUCH_PROMPT = """Demande de retouche n°{n} :

« {message} »
{confirmed}
{history}
=== content.json ===
{content}

Images disponibles dans site/assets/img/ (taille réelle) : {images}

Contenu actuel des fichiers du site (inutile de les relire avec Read) :

{files}

Applique la retouche, puis termine par une réponse courte en français (2 à 4 phrases, sans \
titres ni listes) qui dit ce que tu as changé, ou pourquoi tu ne l'as pas fait.
"""

CONFIRMED_NOTE = ("Le commerçant a CONFIRMÉ cette information : tu peux l'ajouter au site telle "
                  "quelle (elle est désormais dans merchant_facts).\n")


# ---------------------------------------------------------------- historique et versions

def _history_path(settings: Settings) -> Path:
    return settings.out_dir / "chat.json"


def load_history(settings: Settings) -> list[dict]:
    p = _history_path(settings)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def _save_history(settings: Settings, hist: list[dict]) -> None:
    _history_path(settings).write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")


def _versions_dir(settings: Settings) -> Path:
    return settings.out_dir / "versions"


def _text_files(site_dir: Path) -> list[Path]:
    return [p for p in site_dir.rglob("*") if p.is_file() and p.suffix in TEXT_FILES]


def snapshot(settings: Settings, n: int) -> Path:
    """Copie les fichiers HTML/CSS/JS du site (les images ne changent jamais pendant une retouche)."""
    dest = _versions_dir(settings) / f"avant-retouche-{n}"
    if dest.exists():
        shutil.rmtree(dest)
    for p in _text_files(settings.site_dir):
        target = dest / p.relative_to(settings.site_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, target)
    return dest


def undo_last(settings: Settings) -> dict:
    """Remet le site dans l'état d'avant la dernière retouche encore active."""
    hist = load_history(settings)
    last = next((h for h in reversed(hist) if h.get("status") in ("ok", "erreur")), None)
    if last is None:
        raise ValueError("Aucune retouche à annuler.")
    src = _versions_dir(settings) / f"avant-retouche-{last['n']}"
    if not src.exists():
        raise ValueError("La copie d'avant cette retouche est introuvable.")
    for p in _text_files(settings.site_dir):          # pages créées par la retouche comprises
        p.unlink()
    for p in src.rglob("*"):
        if p.is_file():
            target = settings.site_dir / p.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)
    if last.get("fact"):                               # le fait confirmé part avec la retouche
        content = json.loads(settings.content_json.read_text(encoding="utf-8"))
        content["merchant_facts"] = [f for f in content.get("merchant_facts", []) if f.get("retouche") != last["n"]]
        settings.content_json.write_text(json.dumps(content, ensure_ascii=False, indent=1), encoding="utf-8")
    last["status"] = "annulée"
    _save_history(settings, hist)
    _report_line(settings, f"- Retouche n°{last['n']} annulée.")
    emit("chat_undo", n=last["n"])
    return last


# ---------------------------------------------------------------- contrôles

async def _checks(settings: Settings, content: dict, n: int, tag: str) -> list[dict]:
    """Contrôles sans IA : ceux de checks.py + la mise en page dans un vrai navigateur."""
    issues = run_checks(content, settings.site_dir, settings.raw_dir) + check_old_credit(content, settings.site_dir)
    if settings.visual:
        from . import visual
        if visual.available():
            try:
                _, dom = await visual.capture(settings.site_dir,
                                              settings.reports_dir / f"captures-retouche-{n}-{tag}")
                issues += dom
            except Exception:
                pass   # pas de navigateur : on garde les autres contrôles
    return issues


def _serious(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("severity") in ("blocking", "major")]


def _report_line(settings: Settings, line: str) -> None:
    report = settings.out_dir / "REPORT.md"
    text = report.read_text(encoding="utf-8") if report.exists() else ""
    if "## Retouches demandées dans le tableau de bord" not in text:
        text = text.rstrip() + "\n\n## Retouches demandées dans le tableau de bord\n\n"
    report.write_text(text.rstrip("\n") + "\n" + line + "\n", encoding="utf-8")


# ---------------------------------------------------------------- la retouche

async def retouch(settings: Settings, message: str, confirmed: bool = False, log=print) -> dict:
    message = message.strip()
    if not message:
        raise ValueError("Message vide.")
    hist = load_history(settings)
    n = max((h["n"] for h in hist), default=0) + 1
    emit("chat_start", n=n, message=message, confirmed=confirmed)
    INTERACTIVE.set(True)          # réponse rapide, même si le lancement était en --flex
    try:
        return await _retouch(settings, message, confirmed, hist, n, log)
    except Exception as e:   # crédits épuisés, réseau... : le chat doit le dire, pas planter
        entry = {"n": n, "message": message, "confirmed": confirmed, "fact": confirmed,
                 "status": "erreur" if (_versions_dir(settings) / f"avant-retouche-{n}").exists() else "échec",
                 "reply": f"Erreur : {type(e).__name__}: {e}"[:600], "remaining": [], "cost_usd": 0,
                 "date": time.strftime("%Y-%m-%d %H:%M")}
        hist.append(entry)
        _save_history(settings, hist)
        emit("chat_reply", **entry)
        return entry


async def _retouch(settings: Settings, message: str, confirmed: bool, hist: list[dict], n: int, log) -> dict:
    content = json.loads(settings.content_json.read_text(encoding="utf-8"))
    start = time.monotonic()

    before = {i["description"] for i in _serious(await _checks(settings, content, n, "avant"))}
    snapshot(settings, n)
    if confirmed:
        content.setdefault("merchant_facts", []).append(
            {"text": message, "date": time.strftime("%Y-%m-%d"), "retouche": n})
        settings.content_json.write_text(json.dumps(content, ensure_ascii=False, indent=1), encoding="utf-8")

    past = [h for h in hist if h.get("status") == "ok"][-5:]
    history = ("Retouches déjà faites (contexte) :\n" + "\n".join(
        f"- « {h['message']} » → {h['reply'][:300]}" for h in past) + "\n") if past else ""
    imgs = sorted(p.name for p in (settings.site_dir / "assets" / "img").glob("*")) \
        if (settings.site_dir / "assets" / "img").exists() else []
    run = await run_agent(
        provider=settings.provider,
        name=f"retouche-{n}",
        system_prompt=builder.SYSTEM_PROMPT + RETOUCH_RULES,
        prompt=RETOUCH_PROMPT.format(
            n=n, message=message, confirmed=CONFIRMED_NOTE if confirmed else "", history=history,
            content=json.dumps({k: v for k, v in content.items() if k != "removed_by_checks"},
                               ensure_ascii=False, indent=1),
            images=builder._images_with_sizes(settings, imgs) or "(aucune)",
            files=builder._site_files_block(settings.site_dir)),
        cwd=settings.out_dir,
        tools=builder.TOOLS,
        writable_dir=settings.site_dir,
        model=settings.model,
        log_dir=settings.out_dir / "logs",
        effort="medium",
        max_turns=30,
        max_budget_usd=settings.max_budget_usd,
        log=log,
    )
    runs = [run]

    # La retouche a-t-elle cassé quelque chose ? On ne regarde que les problèmes NOUVEAUX.
    new = [i for i in _serious(await _checks(settings, content, n, "apres")) if i["description"] not in before]
    if new:
        emit("chat_fix", n=n, issues=len(new))
        runs.append(await builder.fix(settings, new, round_no=f"retouche-{n}", log=log))
        new = [i for i in _serious(await _checks(settings, content, n, "final")) if i["description"] not in before]

    if settings.visual:                 # les captures du mail suivent les retouches
        from . import visual
        await visual.refresh_preview(settings.out_dir, log=log)

    entry = {
        "n": n, "message": message, "confirmed": confirmed, "fact": confirmed, "status": "ok",
        "reply": (run.text or "Retouche faite.").strip(),
        "remaining": [i["description"] for i in new],
        "cost_usd": round(sum(r.cost_usd for r in runs), 4),
        "duration_s": round(time.monotonic() - start, 1),
        "date": time.strftime("%Y-%m-%d %H:%M"),
    }
    hist.append(entry)
    _save_history(settings, hist)
    _report_line(settings, f"- Retouche n°{n} : « {message} »" + (" (info confirmée par le commerçant)" if confirmed else "")
                 + (f" — {len(new)} problème(s) restant(s)" if new else ""))
    emit("chat_reply", **entry)
    return entry
