"""L'ORCHESTRATEUR : le chef d'orchestre qui enchaîne les étapes.

Ce n'est pas une IA : c'est du Python ordinaire qui décide QUI travaille QUAND,
et ce qu'on transmet de l'un à l'autre. Les agents ne se parlent jamais
directement : ils communiquent par des fichiers (raw/, content.json, site/,
reports/). Avantage : chaque étape est observable, rejouable et testable seule.

    URL ─► [crawler] ─► raw/ ─► [Scanner] ─► content.json ─► [Builder] ─► site/
                                                               ▲            │
                                                               │            ▼
                                                   problèmes   └──── [Vérificateur]
                                                 (max N tours)

La boucle Vérificateur ↔ Builder est le cœur « agentique » : le système
s'auto-corrige jusqu'à ce que le Vérificateur ne trouve plus de problème
bloquant ou important, ou que le nombre maximal de tours soit atteint.
"""

from __future__ import annotations

import json
import time

from .agents import builder, scanner, verifier
from .agents.base import AgentRun
from .config import PRICES_PER_MTOK, Settings
from .crawler import crawl
from .live.events import emit

STEPS = ["crawl", "scan", "build", "verify"]


def _serious(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("severity") in ("blocking", "major")]


async def run_pipeline(settings: Settings, start_at: str = "crawl", log=print) -> dict:
    t0 = time.monotonic()
    settings.out_dir.mkdir(parents=True, exist_ok=True)
    first = STEPS.index(start_at)
    runs: list[AgentRun] = []   # chaque agent lancé, pour le bilan coûts / tokens
    emit("run_start", url=settings.url, provider=settings.provider, model=settings.model,
         price=PRICES_PER_MTOK.get(settings.model),
         max_rounds=settings.max_rounds, start_at=start_at, out_dir=str(settings.out_dir))
    try:
        return await _pipeline(settings, first, runs, t0, log)
    except Exception as e:
        emit("run_error", error=f"{type(e).__name__}: {e}"[:800])
        raise


async def _pipeline(settings: Settings, first: int, runs: list[AgentRun], t0: float, log) -> dict:

    # 1a. Crawler (déterministe)
    if first <= STEPS.index("crawl"):
        log(f"\n[1/4] Crawl de {settings.url}")
        emit("step", step="crawl", status="running")
        res = crawl(settings.url, settings.raw_dir, settings.max_pages, settings.max_images, log=log)
        log(f"  → {len(res.pages)} pages, {sum(1 for i in res.images if i.file)} images, "
            f"{len(res.errors)} erreurs")
        if not res.pages:
            raise RuntimeError("Aucune page récupérée : vérifie l'URL ou la connexion.")
        emit("step", step="crawl", status="done", pages=len(res.pages),
             images=sum(1 for i in res.images if i.file), errors=len(res.errors),
             phones=res.phones, emails=res.emails, socials=res.socials)
    else:
        emit("step", step="crawl", status="skipped")

    # 1b. Agent Scanner
    if first <= STEPS.index("scan"):
        log("\n[2/4] Agent Scanner : extraction du contenu")
        emit("step", step="scan", status="running")
        content, scan_runs = await scanner.run_scanner(settings, log=log)
        runs.extend(scan_runs)
        kept = sum(1 for i in content["images"] if i.get("keep"))
        log(f"  → content.json : {len(content.get('pages', []))} pages, {kept} images retenues")
        emit("step", step="scan", status="done")
    else:
        content = scanner.load_content(settings.content_json)
        emit("step", step="scan", status="skipped")

    # 1c. Avis Google (option --reviews) : API officielle, pas d'IA
    if settings.reviews and first <= STEPS.index("build"):
        from .agents.scanner import render_markdown
        from .reviews import ReviewsError, fetch_reviews
        try:
            data = fetch_reviews(content, settings.raw_dir)
            content["google_reviews"] = data
            settings.content_json.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
            settings.content_md.write_text(render_markdown(content), encoding="utf-8")
            log(f"  ★ Avis Google : {data['rating']}/5 ({data['count']} avis), "
                f"{len(data['reviews'])} avis 4-5 étoiles retenus")
            emit("reviews", rating=data["rating"], count=data["count"], shown=len(data["reviews"]),
                 reviews=data["reviews"], maps_url=data["maps_url"])
        except (ReviewsError, OSError, ValueError) as e:
            log(f"  ! Avis Google non ajoutés : {e}")
            emit("reviews", error=str(e))

    # 2. Agent Builder
    if first <= STEPS.index("build"):
        log("\n[3/4] Agent Builder : création du nouveau site")
        emit("step", step="build", status="running")
        run = await builder.build(settings, content, log=log)
        runs.append(run)
        emit("step", step="build", status="done")
    else:
        emit("step", step="build", status="skipped")

    # 3. Boucle Vérificateur -> Builder
    log(f"\n[4/4] Boucle de vérification (max {settings.max_rounds} tours)")
    report: dict = {}
    emit("step", step="verify", status="running")
    for round_no in range(1, settings.max_rounds + 1):
        emit("round_start", round=round_no)
        report, vruns = await verifier.verify(settings, content, round_no, log=log)
        runs.extend(vruns)
        serious = _serious(report["issues"])
        log(f"  → tour {round_no} : {len(report['issues'])} problème(s), dont {len(serious)} bloquant(s)/important(s)")
        for i in serious:
            log(f"     - [{i['severity']}] {i['description']}")
        emit("round_result", round=round_no, summary=report.get("summary", ""), issues=report["issues"],
             serious=len(serious))
        if not serious:
            log("  ✔ Le Vérificateur ne trouve plus rien d'important.")
            break
        if round_no == settings.max_rounds:
            log("  ⚠ Nombre maximal de tours atteint : problèmes restants dans le rapport.")
            break
        emit("fix_start", round=round_no, issues=len(serious))
        fix_run = await builder.fix(settings, serious, round_no, log=log)
        runs.append(fix_run)

    # Captures du site fini (une par page + l'accueil sur téléphone) : pièces jointes du mail.
    if settings.visual:
        from . import visual
        if await visual.refresh_preview(settings.out_dir, log=log):
            log("  · captures pour le mail (une par page + accueil sur téléphone) : dossier apercu/")

    summary = {
        "url": settings.url,
        "site_dir": str(settings.site_dir),
        "rounds": report.get("round", 0),
        "remaining_issues": report.get("issues", []),
        "provider": settings.provider,
        "model": settings.model,
        "costs_usd": {r.name: round(r.cost_usd, 3) for r in runs},
        "total_cost_usd": round(sum(r.cost_usd for r in runs), 2),
        "tokens": {"input": sum(r.input_tokens for r in runs), "cached": sum(r.cached_tokens for r in runs),
                   "output": sum(r.output_tokens for r in runs)},
        "removed": content.get("removed_by_checks", []),
        "duration_min": round((time.monotonic() - t0) / 60, 1),
    }
    (settings.out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                                   encoding="utf-8")
    _write_report(settings, summary, report)
    emit("step", step="verify", status="done")
    emit("run_end", summary=summary, costs=[{"agent": r.name, "cost_usd": r.cost_usd,
                                             "input": r.input_tokens, "cached": r.cached_tokens,
                                             "output": r.output_tokens, "duration_s": r.duration_s}
                                            for r in runs])
    return summary


def _write_report(settings: Settings, summary: dict, report: dict) -> None:
    lines = [f"# Rapport ReCode : {settings.url}", "",
             f"- Tours de vérification : {summary['rounds']}",
             f"- Durée : {summary['duration_min']} min",
             f"- IA : {summary['provider']} ({summary['model']})",
             f"- Coût estimé des agents : ${summary['total_cost_usd']}",
             f"- Tokens : {summary['tokens']['input']:,} lus (dont {summary['tokens']['cached']:,} en cache) / "
             f"{summary['tokens']['output']:,} écrits", "",
             "## Retiré de content.json (absent de l'ancien site)", "",
             *([f"- {r}" for r in (summary.get('removed') or [])] or ["Rien."]), "",
             "## Avis du Vérificateur", "", report.get("summary", ""), "",
             "## Problèmes restants", ""]
    if not report.get("issues"):
        lines.append("Aucun.")
    for i in report.get("issues", []):
        lines.append(f"- **{i['severity']}** ({i.get('category', '')}, {i.get('source', '')}) : {i['description']}")
    (settings.out_dir / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
