"""Moteur CLAUDE : lance un agent avec le Claude Agent SDK.

Ici, le SDK fournit tout : la boucle de l'agent ET les outils (Read, Write,
Edit, Glob, Grep). On se contente de configurer l'agent : son rôle, ses outils,
son garde-fou d'écriture et le format de sa réponse.
Comparer avec gemini_backend.py, où on écrit la boucle et les outils nous-mêmes.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    HookMatcher,
    ResultMessage,
    TextBlock,
    ToolUseBlock,
    query,
)

from ..live.events import agent_role, emit
from .base import AgentRun

WRITE_TOOLS = "Write|Edit|MultiEdit|NotebookEdit"


def _write_guard(allowed_dir: Path):
    """Crée un hook qui interdit à l'agent d'écrire en dehors de `allowed_dir`.

    Un *hook* est une fonction Python appelée par le SDK avant chaque utilisation
    d'outil. Elle peut laisser passer ou refuser. C'est notre ceinture de sécurité :
    même si l'agent se trompe, il ne peut pas abîmer les données d'entrée.
    """
    allowed = allowed_dir.resolve()

    async def guard(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        tool_input = input_data.get("tool_input", {}) or {}
        path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        cwd = Path(input_data.get("cwd") or ".")
        target = (cwd / path).resolve() if path else None
        if target is None or not target.is_relative_to(allowed):
            emit("tool_call", agent="garde-fou", role="builder", tool=input_data.get("tool_name", "Write"),
                 target=str(path), ok=False, guard=True, error="Écriture refusée par le garde-fou")
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": (
                        f"Écriture refusée : tu ne peux écrire que dans {allowed}."
                    ),
                }
            }
        return {}

    return guard


def _logs_guard(cwd: Path):
    """Interdit de relire les journaux (logs/) : inutiles pour l'agent et très coûteux en tokens."""
    logs = (cwd / "logs").resolve()

    async def guard(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        inp = input_data.get("tool_input", {}) or {}
        path = inp.get("file_path") or inp.get("path") or ""
        if path and (cwd / path).resolve().is_relative_to(logs):
            return {"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": "Les journaux (logs/) ne servent pas à ta tâche."}}
        return {}

    return guard


def _short(tool: ToolUseBlock) -> str:
    """Résumé d'un appel d'outil sur une ligne, pour le journal."""
    inp = tool.input or {}
    arg = inp.get("file_path") or inp.get("pattern") or inp.get("path") or inp.get("command") or ""
    return f"{tool.name}({str(arg)[:90]})"


async def run_claude_agent(
    *,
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
    """Lance un agent et attend qu'il ait fini. Renvoie un AgentRun."""
    matchers = [HookMatcher(matcher="Read|Grep|Glob", hooks=[_logs_guard(cwd)])]
    if writable_dir is not None:
        matchers.append(HookMatcher(matcher=WRITE_TOOLS, hooks=[_write_guard(writable_dir)]))
    hooks = {"PreToolUse": matchers}

    options = ClaudeAgentOptions(
        system_prompt=system_prompt,
        model=model,
        cwd=str(cwd),
        tools=tools,                     # les SEULS outils que l'agent voit
        allowed_tools=tools,             # ... et ils sont pré-autorisés (pas de question)
        permission_mode="acceptEdits",
        hooks=hooks,
        max_turns=max_turns,
        max_budget_usd=max_budget_usd,
        effort=effort,
        setting_sources=[],              # n'hérite d'aucun réglage Claude Code de la machine
        output_format=({"type": "json_schema", "schema": output_schema} if output_schema else None),
    )

    log_dir.mkdir(parents=True, exist_ok=True)
    transcript = (log_dir / f"{name}.jsonl").open("a", encoding="utf-8")
    run = AgentRun(name=name)
    start = time.monotonic()
    log(f"  ▶ agent {name} démarre (modèle {model})")

    try:
        async for message in query(prompt=prompt, options=options):
            if isinstance(message, AssistantMessage):
                for block in message.content:
                    if isinstance(block, ToolUseBlock):
                        line = _short(block)
                        run.tool_calls.append(line)
                        inp = block.input or {}
                        emit("tool_call", agent=name, role=agent_role(name), tool=block.name, ok=True,
                             target=str(inp.get("file_path") or inp.get("pattern") or ""),
                             size=len(str(inp.get("content", ""))) or None)
                        log(f"    · {line}")
                        transcript.write(json.dumps({"tool": block.name, "input": block.input},
                                                    ensure_ascii=False) + "\n")
                    elif isinstance(block, TextBlock) and block.text.strip():
                        run.text = block.text
                        emit("agent_text", agent=name, role=agent_role(name), text=block.text[:800])
                        transcript.write(json.dumps({"text": block.text}, ensure_ascii=False) + "\n")
            elif isinstance(message, ResultMessage):
                run.cost_usd = message.total_cost_usd or 0.0
                run.turns = message.num_turns
                run.is_error = message.is_error
                run.structured = message.structured_output
                usage = message.usage or {}
                run.input_tokens = (usage.get("input_tokens", 0) + usage.get("cache_read_input_tokens", 0)
                                    + usage.get("cache_creation_input_tokens", 0))
                run.cached_tokens = usage.get("cache_read_input_tokens", 0)
                run.output_tokens = usage.get("output_tokens", 0)
                if message.result:
                    run.text = message.result
                transcript.write(json.dumps({"result": message.subtype, "cost_usd": run.cost_usd,
                                             "turns": run.turns}, ensure_ascii=False) + "\n")
    finally:
        transcript.close()

    run.duration_s = time.monotonic() - start
    status = "ERREUR" if run.is_error else "ok"
    log(f"  ■ agent {name} terminé [{status}] : {run.turns} tours, "
        f"{len(run.tool_calls)} outils, {run.duration_s:.0f}s, ${run.cost_usd:.2f}")
    return run
