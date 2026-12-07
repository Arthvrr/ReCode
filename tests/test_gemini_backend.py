"""Test de la boucle d'agent Gemini SANS appeler Google : on remplace le modèle
par un faux qui joue un scénario écrit à l'avance. On vérifie ainsi la mécanique :
exécution des outils, garde-fou d'écriture, sortie JSON finale."""
import asyncio
import json

import pytest

pytest.importorskip("google.genai")
from google.genai import types  # noqa: E402

from recode.agents import gemini_backend  # noqa: E402


def _resp(parts, text_json=None):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=parts))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=10, candidates_token_count=5),
    )


def _call(name, **args):
    return types.Part(function_call=types.FunctionCall(name=name, args=args, id=name + str(len(args))))


class FakeModels:
    def __init__(self, script):
        self.script, self.seen = list(script), []

    async def generate_content(self, model, contents, config):
        self.seen.append(contents[-1])
        return self.script.pop(0)


class FakeClient:
    def __init__(self, script):
        self.aio = type("Aio", (), {})()
        self.aio.models = FakeModels(script)


def test_agent_loop_tools_guard_and_json(tmp_path, monkeypatch):
    (tmp_path / "content.json").write_text('{"name": "Test"}')
    (tmp_path / "site").mkdir()
    script = [
        _resp([_call("Read", file_path="content.json")]),
        _resp([_call("Write", file_path="site/index.html", content="<h1>Test</h1>"),
               _call("Write", file_path="content.json", content="cassé")]),   # doit être refusé
        _resp([_call("Edit", file_path="site/index.html", old_string="Test", new_string="Bonjour")]),
        _resp([types.Part.from_text(text="Fini.")]),
        _resp([types.Part.from_text(text='{"ok": true}')]),                   # sortie structurée
    ]
    fake = FakeClient(script)
    monkeypatch.setattr(gemini_backend.genai, "Client", lambda **kw: fake)

    run = asyncio.run(gemini_backend.run_gemini_agent(
        name="t", system_prompt="s", prompt="p", cwd=tmp_path, tools=["Read", "Write", "Edit"],
        model="fake", log_dir=tmp_path / "logs", writable_dir=tmp_path / "site",
        output_schema={"type": "object", "required": ["ok"], "properties": {"ok": {"type": "boolean"}}},
        log=lambda *a: None))

    assert (tmp_path / "site" / "index.html").read_text() == "<h1>Bonjour</h1>"
    assert json.loads((tmp_path / "content.json").read_text()) == {"name": "Test"}   # protégé
    refused = fake.aio.models.seen[2].parts[1].function_response.response
    assert "refusée" in refused["error"]
    assert run.structured == {"ok": True} and run.text == "Fini." and run.turns == 4
    assert run.input_tokens == 50


def test_stale_reads_are_forgotten():
    big = "x" * 5000
    history = [
        types.Content(role="user", parts=[types.Part.from_text(text="p")]),
        types.Content(role="model", parts=[_call("Read", file_path="site/a.html")]),
        types.Content(role="user", parts=[types.Part.from_function_response(name="Read", response={"output": big})]),
        types.Content(role="model", parts=[_call("Read", file_path="site/a.html")]),
        types.Content(role="user", parts=[types.Part.from_function_response(name="Read", response={"output": big})]),
    ]
    reads = [(2, 0, "site/a.html"), (4, 0, "site/a.html")]
    gemini_backend._forget_stale_reads(history, reads, {"site/a.html"})
    assert history[2].parts[0].function_response.response["output"] == gemini_backend.STALE
    assert history[4].parts[0].function_response.response["output"] == big   # la plus récente reste


def test_flex_tier_and_fallback(tmp_path, monkeypatch):
    """--flex : les appels partent en Flex ; un refus 503 est refait au tarif normal."""
    from google.genai import errors

    tiers = []

    class FlexModels:
        calls = 0

        async def generate_content(self, model, contents, config):
            tiers.append(config.service_tier)
            FlexModels.calls += 1
            if FlexModels.calls == 1:
                raise errors.ServerError(503, {"error": {"message": "overloaded", "status": "UNAVAILABLE"}})
            return _resp([types.Part.from_text(text="Fini.")])

    client = type("C", (), {})()
    client.aio = type("Aio", (), {})()
    client.aio.models = FlexModels()
    monkeypatch.setattr(gemini_backend.genai, "Client", lambda **kw: client)
    monkeypatch.setenv("RECODE_FLEX", "1")
    run = asyncio.run(gemini_backend.run_gemini_agent(
        name="t", system_prompt="s", prompt="p", cwd=tmp_path, tools=["Read"], model="gemini-3.8-flash",
        log_dir=tmp_path / "logs", log=lambda *a: None))
    assert tiers == [types.ServiceTier.FLEX, None]      # Flex refusé, puis tarif normal
    assert run.flex_fallbacks == 1 and run.text == "Fini."
