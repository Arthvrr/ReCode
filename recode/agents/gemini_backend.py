"""Moteur GEMINI : la boucle d'agent écrite à la main, avec l'API Gemini de Google.

Avec Claude, le Claude Agent SDK fournit la boucle et les outils. Ici, on les
écrit nous-mêmes. C'est le meilleur moyen de voir ce qu'est vraiment un agent :

    historique = [consigne]
    répéter :
        réponse = modèle(historique, liste des outils)
        si la réponse demande des outils :
            exécuter chaque outil en Python
            ajouter les résultats à l'historique
        sinon :
            c'est fini

Le modèle ne touche jamais au disque lui-même : il DEMANDE un outil (« lis tel
fichier »), et c'est notre code qui décide de le faire ou non. C'est là qu'on
place le garde-fou : chemins limités au dossier de travail, écriture limitée à
`writable_dir`.

Les outils imitent ceux de Claude (mêmes noms, mêmes paramètres) pour que les
prompts des agents fonctionnent tels quels avec les deux fournisseurs.
"""

from __future__ import annotations

import fnmatch
import json
import mimetypes
import re
import time
from pathlib import Path
from typing import Any

import jsonschema
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from ..config import FLEX_DISCOUNT, PRICES_PER_MTOK, flex_mode
from ..live.events import agent_role, emit
from .base import AgentRun

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
MAX_READ_LINES = 2000
MAX_GREP_RESULTS = 200

# Niveau de réflexion demandé au modèle (même vocabulaire que pour Claude).
THINKING = {"low": "LOW", "medium": "MEDIUM", "high": "HIGH", "xhigh": "HIGH", "max": "HIGH"}


# ----------------------------------------------------------------- les outils
class ToolError(Exception):
    """Erreur renvoyée au modèle (il peut alors corriger sa demande)."""


class Workspace:
    """Exécute les outils, en restant dans le dossier de travail."""

    HIDDEN = ("logs",)   # journaux des agents : inutiles pour eux, et très coûteux à relire

    def __init__(self, cwd: Path, writable_dir: Path | None):
        self.cwd = cwd.resolve()
        self.writable = writable_dir.resolve() if writable_dir else None

    def _hidden(self, p: Path) -> bool:
        return any(p.is_relative_to(self.cwd / h) for h in self.HIDDEN)

    def _path(self, p: str, write: bool = False) -> Path:
        target = (self.cwd / p).resolve()
        if not target.is_relative_to(self.cwd):
            raise ToolError(f"Accès refusé : {p} est en dehors du dossier de travail.")
        if self._hidden(target):
            raise ToolError("Les journaux (logs/) ne servent pas à ta tâche : utilise les données fournies.")
        if write and (self.writable is None or not target.is_relative_to(self.writable)):
            raise ToolError(f"Écriture refusée : tu ne peux écrire que dans "
                            f"{self.writable.relative_to(self.cwd) if self.writable else '(nulle part)'}/.")
        return target

    def _rel(self, p: Path) -> str:
        return str(p.relative_to(self.cwd))

    # Chaque méthode = un outil. Elle renvoie (texte, image éventuelle).
    def Read(self, file_path: str, offset: int = 1, limit: int = MAX_READ_LINES):
        path = self._path(file_path)
        if not path.is_file():
            raise ToolError(f"Fichier introuvable : {file_path}")
        if path.suffix.lower() in IMAGE_EXT:  # le modèle « voit » l'image
            mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
            return f"Image {file_path} ({path.stat().st_size} octets).", (path.read_bytes(), mime)
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(int(offset), 1) - 1
        chunk = lines[start:start + int(limit)]
        text = "\n".join(f"{start + i + 1}\t{line}" for i, line in enumerate(chunk))
        if start + len(chunk) < len(lines):
            text += f"\n... ({len(lines)} lignes au total ; relis avec offset={start + len(chunk) + 1})"
        return text, None

    def Write(self, file_path: str, content: str):
        path = self._path(file_path, write=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return f"Fichier écrit : {file_path} ({len(content)} caractères).", None

    def Edit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False):
        path = self._path(file_path, write=True)
        if not path.is_file():
            raise ToolError(f"Fichier introuvable : {file_path}")
        text = path.read_text(encoding="utf-8")
        count = text.count(old_string)
        if count == 0:
            raise ToolError("old_string introuvable dans le fichier. Relis le fichier et recopie le texte exact.")
        if count > 1 and not replace_all:
            raise ToolError(f"old_string apparaît {count} fois : ajoute du contexte ou mets replace_all=true.")
        path.write_text(text.replace(old_string, new_string) if replace_all
                        else text.replace(old_string, new_string, 1), encoding="utf-8")
        return f"Fichier modifié : {file_path} ({count if replace_all else 1} remplacement(s)).", None

    def Glob(self, pattern: str, path: str = "."):
        base = self._path(path)
        found = sorted(self._rel(p) for p in base.glob(pattern) if p.is_file() and not self._hidden(p))
        return ("\n".join(found[:500]) or "(aucun fichier)"), None

    def Grep(self, pattern: str, path: str = ".", glob: str = "*"):
        try:
            rx = re.compile(pattern, re.I)
        except re.error as e:
            raise ToolError(f"Expression régulière invalide : {e}")
        base = self._path(path)
        files = [base] if base.is_file() else [p for p in base.rglob("*") if p.is_file() and not self._hidden(p)]
        out = []
        for f in files:
            if not fnmatch.fnmatch(f.name, glob) or f.suffix.lower() in IMAGE_EXT:
                continue
            for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if rx.search(line):
                    out.append(f"{self._rel(f)}:{n}: {line.strip()[:300]}")
                    if len(out) >= MAX_GREP_RESULTS:
                        return "\n".join(out) + "\n... (résultats tronqués)", None
        return ("\n".join(out) or "(aucun résultat)"), None


def _s(desc: str, **extra) -> dict:
    return {"type": "string", "description": desc, **extra}


# Description des outils pour le modèle (nom, rôle, paramètres en JSON Schema).
TOOL_SPECS: dict[str, dict] = {
    "Read": {"description": "Lit un fichier texte (avec numéros de ligne) ou affiche une image.",
             "parameters": {"type": "object", "required": ["file_path"], "properties": {
                 "file_path": _s("Chemin relatif au dossier de travail"),
                 "offset": {"type": "integer", "description": "Première ligne à lire (1 par défaut)"},
                 "limit": {"type": "integer", "description": "Nombre de lignes (2000 par défaut)"}}}},
    "Write": {"description": "Crée ou remplace entièrement un fichier.",
              "parameters": {"type": "object", "required": ["file_path", "content"], "properties": {
                  "file_path": _s("Chemin relatif"), "content": _s("Contenu complet du fichier")}}},
    "Edit": {"description": "Remplace un texte exact par un autre dans un fichier existant.",
             "parameters": {"type": "object", "required": ["file_path", "old_string", "new_string"],
                            "properties": {
                                "file_path": _s("Chemin relatif"),
                                "old_string": _s("Texte exact à remplacer (doit être unique)"),
                                "new_string": _s("Nouveau texte"),
                                "replace_all": {"type": "boolean", "description": "Remplacer toutes les occurrences"}}}},
    "Glob": {"description": "Liste les fichiers correspondant à un motif, ex. 'raw/pages/*.txt' ou 'site/**/*'.",
             "parameters": {"type": "object", "required": ["pattern"], "properties": {
                 "pattern": _s("Motif glob"), "path": _s("Dossier de départ (défaut : .)")}}},
    "Grep": {"description": "Cherche une expression régulière (insensible à la casse) dans les fichiers.",
             "parameters": {"type": "object", "required": ["pattern"], "properties": {
                 "pattern": _s("Expression régulière"), "path": _s("Fichier ou dossier (défaut : .)"),
                 "glob": _s("Filtre sur le nom de fichier, ex. '*.html'")}}},
}


async def _available_models(client) -> str:
    names = []
    async for m in await client.aio.models.list():
        if "generateContent" in (m.supported_actions or []) and "gemini" in (m.name or ""):
            names.append(m.name.removeprefix("models/"))
    return ", ".join(sorted(names)) or "(aucun)"


def _text_of(content: types.Content | None) -> str:
    """Texte de la réponse, sans les parties « appel d'outil » ni les pensées."""
    return "".join(p.text for p in (content.parts or []) if p.text and not p.thought) if content else ""


STALE = "[ancienne version de ce fichier retirée pour économiser des tokens : relis-le si besoin]"


def _forget_stale_reads(history: list[types.Content], reads: list[tuple[int, int, str]],
                        touched: set[str]) -> None:
    """Économie de tokens : quand un fichier vient d'être relu ou modifié, ses anciennes
    lectures dans l'historique sont périmées. On remplace leur contenu par une note courte,
    sinon elles seraient renvoyées au modèle à chaque tour, pour rien.

    `reads` liste les lectures passées : (position dans l'historique, position de la partie, fichier).
    """
    last = len(history) - 1          # le tour qu'on vient d'ajouter : on n'y touche pas
    for h_idx, p_idx, path in reads:
        if path in touched and h_idx < last:
            fr = history[h_idx].parts[p_idx].function_response
            if len(str(fr.response.get("output", ""))) > 2000:
                fr.response = {"output": STALE}


# ------------------------------------------------------------- la boucle
async def run_gemini_agent(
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
    log=print,
) -> AgentRun:
    # Le client lit la clé dans la variable d'environnement GEMINI_API_KEY.
    # Mode --flex : on passe par le niveau « Flex » de Gemini, 50 % moins cher. Les réponses
    # arrivent en 1 à 15 min au lieu de quelques secondes, et Google peut refuser la requête
    # (503/429) quand ses serveurs sont chargés : on réessaie plus longtemps, puis on bascule
    # en tarif normal pour cet appel-là plutôt que de faire échouer tout le lancement.
    flex = flex_mode()
    retry = (types.HttpRetryOptions(attempts=6, initial_delay=15, max_delay=240,
                                    http_status_codes=[429, 500, 502, 503, 504]) if flex else
             types.HttpRetryOptions(attempts=5, http_status_codes=[429, 500, 502, 503, 504]))
    client = genai.Client(http_options=types.HttpOptions(retry_options=retry, timeout=900_000 if flex else None))
    tier = types.ServiceTier.FLEX if flex else None

    async def ask(**kw):
        """Un appel au modèle, en Flex si demandé, avec repli sur le tarif normal."""
        run.calls += 1
        if tier is None:
            return await client.aio.models.generate_content(**kw)
        cfg = kw.pop("config")
        try:
            return await client.aio.models.generate_content(config=cfg.model_copy(update={"service_tier": tier}), **kw)
        except genai_errors.APIError as e:
            if e.code not in (429, 503):
                raise
            run.flex_fallbacks += 1
            log(f"  · {name} : serveurs Flex saturés, cet appel passe au tarif normal")
            return await client.aio.models.generate_content(config=cfg, **kw)
    ws = Workspace(cwd, writable_dir)
    declarations = [types.FunctionDeclaration(name=t, description=TOOL_SPECS[t]["description"],
                                              parameters_json_schema=TOOL_SPECS[t]["parameters"])
                    for t in tools]
    thinking = types.ThinkingConfig(thinking_level=THINKING[effort]) if effort else None
    config = types.GenerateContentConfig(
        system_instruction=system_prompt,
        tools=[types.Tool(function_declarations=declarations)],
        # On veut exécuter les outils NOUS-MÊMES, pas laisser le SDK le faire en douce.
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        thinking_config=thinking,
    )

    log_dir.mkdir(parents=True, exist_ok=True)
    transcript = (log_dir / f"{name}.jsonl").open("a", encoding="utf-8")
    run = AgentRun(name=name)
    start = time.monotonic()
    log(f"  ▶ agent {name} démarre (Gemini, modèle {model})")

    # L'historique de la conversation : c'est la « mémoire » de l'agent.
    history: list[types.Content] = [types.Content(role="user", parts=[types.Part.from_text(text=prompt)])]
    reads: list[tuple[int, int, str]] = []   # lectures de fichiers, pour oublier les périmées

    def account(resp) -> None:
        u = resp.usage_metadata
        if u:
            run.input_tokens += u.prompt_token_count or 0
            run.cached_tokens += u.cached_content_token_count or 0
            run.output_tokens += (u.candidates_token_count or 0) + (u.thoughts_token_count or 0)

    try:
        for turn in range(1, max_turns + 1):
            run.turns = turn
            resp = await ask(model=model, contents=history, config=config)
            account(resp)
            emit("agent_usage", agent=name, role=agent_role(name), turn=turn, input_tokens=run.input_tokens,
                 cached_tokens=run.cached_tokens, output_tokens=run.output_tokens)
            if not resp.candidates or resp.candidates[0].content is None:
                raise RuntimeError(f"Réponse vide de Gemini (raison : {resp.candidates[0].finish_reason if resp.candidates else 'inconnue'})")
            # On garde la réponse du modèle telle quelle dans l'historique
            # (elle contient des « signatures de pensée » que Gemini doit retrouver).
            history.append(resp.candidates[0].content)
            text = _text_of(resp.candidates[0].content)
            if text.strip():
                run.text = text
                emit("agent_text", agent=name, role=agent_role(name), text=text[:800])
                transcript.write(json.dumps({"text": text}, ensure_ascii=False) + "\n")

            calls = resp.function_calls or []
            if not calls:          # plus d'outil demandé : l'agent a fini
                break

            # Exécuter chaque outil demandé, puis renvoyer tous les résultats d'un coup.
            result_parts = []
            touched: set[str] = set()
            for call in calls:
                args = dict(call.args or {})
                line = f"{call.name}({str(args.get('file_path') or args.get('pattern') or '')[:90]})"
                run.tool_calls.append(line)
                log(f"    · {line}")
                transcript.write(json.dumps({"tool": call.name, "input": {k: (v if k != 'content' else f'<{len(v)} car.>') for k, v in args.items()}},
                                            ensure_ascii=False) + "\n")
                image = None
                try:
                    if call.name not in tools:
                        raise ToolError(f"Outil {call.name} non autorisé pour cet agent.")
                    text, image = getattr(ws, call.name)(**args)
                    response = {"output": text}
                except ToolError as e:
                    response = {"error": str(e)}
                except TypeError as e:  # mauvais paramètres
                    response = {"error": f"Paramètres invalides : {e}"}
                emit("tool_call", agent=name, role=agent_role(name), tool=call.name,
                     target=str(args.get("file_path") or args.get("pattern") or ""),
                     ok="error" not in response, error=response.get("error", ""),
                     size=len(str(args.get("content", ""))) or None,
                     guard="refusé" in response.get("error", ""))
                parts = [types.FunctionResponsePart.from_bytes(data=image[0], mime_type=image[1])] if image else None
                result_parts.append(types.Part.from_function_response(
                    name=call.name, response=response, parts=parts, id=call.id))
                if call.name in ("Read", "Write", "Edit") and args.get("file_path"):
                    touched.add(args["file_path"])
                    if call.name == "Read" and "output" in response:
                        reads.append((len(history), len(result_parts) - 1, args["file_path"]))
            history.append(types.Content(role="user", parts=result_parts))
            _forget_stale_reads(history, reads, touched)
        else:
            log(f"  ⚠ {name} : nombre maximal de tours atteint ({max_turns})")

        # Sortie structurée : un dernier appel SANS outils, contraint par le schéma JSON.
        if output_schema is not None:
            history.append(types.Content(role="user", parts=[types.Part.from_text(
                text="Rends maintenant ton résultat final, complet, au format JSON demandé.")]))
            resp = await ask(
                model=model, contents=history,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt, thinking_config=thinking,
                    response_mime_type="application/json", response_json_schema=output_schema))
            account(resp)
            data = json.loads(_text_of(resp.candidates[0].content))
            jsonschema.validate(data, output_schema)   # on ne fait pas confiance aveuglément
            run.structured = data
    except genai_errors.ClientError as e:
        run.is_error = True
        if e.code == 404:   # nom de modèle inconnu : on aide en listant ceux disponibles
            raise RuntimeError(f"Le modèle « {model} » n'existe pas pour ta clé.\n"
                               f"Modèles Gemini disponibles : {await _available_models(client)}\n"
                               f"Relance avec --model <nom>.") from e
        raise
    except Exception as e:
        run.is_error = True
        run.text = f"{type(e).__name__}: {e}"
        raise
    finally:
        transcript.write(json.dumps({"turns": run.turns, "input_tokens": run.input_tokens,
                                     "output_tokens": run.output_tokens}) + "\n")
        transcript.close()
        run.duration_s = time.monotonic() - start

    price = PRICES_PER_MTOK.get(model)
    if price:
        run.cost_usd = ((run.input_tokens - run.cached_tokens) * price[0] + run.cached_tokens * price[1]
                        + run.output_tokens * price[2]) / 1e6
        if flex and run.calls:   # remise Flex, sauf sur les appels repassés au tarif normal
            run.cost_usd *= 1 - FLEX_DISCOUNT * (1 - run.flex_fallbacks / run.calls)
    cache_pct = 100 * run.cached_tokens / run.input_tokens if run.input_tokens else 0
    log(f"  ■ agent {name} terminé : {run.turns} tours, {len(run.tool_calls)} outils, "
        f"{run.duration_s:.0f}s, {run.input_tokens:,} tokens lus ({cache_pct:.0f}% en cache) / "
        f"{run.output_tokens:,} écrits" + (f", ≈ ${run.cost_usd:.2f}" if price else "") + (" (tarif Flex)" if flex else ""))
    return run
