"""Brique commune aux 3 agents : lancer un agent et suivre ce qu'il fait.

Qu'est-ce qu'un « agent » ici ? C'est un modèle d'IA placé dans une boucle :
    1. il lit la consigne (le prompt),
    2. il décide d'utiliser un outil (lire un fichier, écrire un fichier...),
    3. notre programme exécute l'outil et lui renvoie le résultat,
    4. il recommence jusqu'à ce qu'il estime la tâche terminée.

Pour chaque agent, on définit :
    - son rôle (system prompt),
    - les outils auxquels il a droit (principe du moindre privilège),
    - où il a le droit d'écrire (garde-fou),
    - le format de sa réponse finale (JSON validé par un schéma, si besoin).

ReCode sait faire tourner cette boucle avec deux fournisseurs d'IA :
    - claude_backend.py : avec le Claude Agent SDK, qui fournit boucle et outils ;
    - gemini_backend.py : avec l'API Gemini, où la boucle et les outils sont écrits à la main.
Les agents (scanner, builder, verifier) appellent seulement run_agent() ci-dessous
et ne savent pas quel fournisseur tourne derrière : c'est une « abstraction ».
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..live.events import agent_role, emit


@dataclass
class AgentRun:
    """Ce qu'on récupère à la fin d'un agent."""
    name: str
    text: str = ""                          # dernier message texte de l'agent
    structured: Any = None                  # sortie JSON validée (si output_schema)
    cost_usd: float = 0.0                   # connu avec Claude ; 0 avec Gemini (voir tokens)
    input_tokens: int = 0                   # tokens lus au total...
    cached_tokens: int = 0                  # ... dont servis par le cache (10x moins chers)
    output_tokens: int = 0
    turns: int = 0
    duration_s: float = 0.0
    is_error: bool = False
    tool_calls: list[str] = field(default_factory=list)
    calls: int = 0                          # appels au modèle (mode --flex : pour la remise Flex)
    flex_fallbacks: int = 0                 # appels Flex refusés, refaits au tarif normal


async def run_agent(
    *,
    provider: str,
    name: str,
    system_prompt: str,
    prompt: str,
    cwd: Path,
    tools: list[str],
    model: str,
    log_dir: Path,
    writable_dir: Path | None = None,
    output_schema: dict | None = None,
    effort: str | None = None,
    max_turns: int = 80,
    max_budget_usd: float | None = None,
    log=print,
) -> AgentRun:
    """Lance un agent avec le fournisseur choisi et attend qu'il ait fini."""
    emit("agent_start", agent=name, role=agent_role(name), provider=provider, model=model,
         tools=tools, effort=effort, prompt_chars=len(prompt), structured=output_schema is not None)
    try:
        run = await _dispatch(provider, max_budget_usd, name=name, system_prompt=system_prompt,
                              prompt=prompt, cwd=cwd, tools=tools, model=model, log_dir=log_dir,
                              writable_dir=writable_dir, output_schema=output_schema, effort=effort,
                              max_turns=max_turns, log=log)
    except Exception as e:
        emit("agent_error", agent=name, role=agent_role(name), error=f"{type(e).__name__}: {e}"[:500])
        raise
    emit("agent_end", agent=name, role=agent_role(name), turns=run.turns, tools=len(run.tool_calls),
         input_tokens=run.input_tokens, cached_tokens=run.cached_tokens, output_tokens=run.output_tokens,
         cost_usd=round(run.cost_usd, 4), duration_s=round(run.duration_s, 1), text=run.text[:600])
    return run


async def _dispatch(provider: str, max_budget_usd, **kwargs) -> AgentRun:
    if provider == "gemini":
        from .gemini_backend import run_gemini_agent  # import tardif : SDK installé seulement si utilisé
        return await run_gemini_agent(**kwargs)
    if provider == "claude":
        from .claude_backend import run_claude_agent
        return await run_claude_agent(max_budget_usd=max_budget_usd, **kwargs)
    raise ValueError(f"Fournisseur inconnu : {provider} (attendu : claude ou gemini)")
