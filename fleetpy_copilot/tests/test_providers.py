"""Tests for the swappable real-provider layer: reply parsing, the prompt builder,
the factory switch, and skip-if-unavailable contract tests for the live backends.

The factory + parsing are covered deterministically with NO network. Live backends
(hai proxy / Anthropic / OpenAI) are only exercised when actually reachable, so the
suite stays green on every machine and in CI.
"""
import os

import pytest

import fleetpy_copilot.llm._prompting as _prompting
import fleetpy_copilot.llm.providers as providers
from fleetpy_copilot.llm.provider import MockProvider, Provider
from fleetpy_copilot.llm.providers import (
    AnthropicProvider, OpenAICompatProvider, make_provider,
)


# --- reply parsing -------------------------------------------------------------

def test_parse_plain_json():
    assert _prompting.parse_reply('{"a": 1, "b": "x"}') == {"a": 1, "b": "x"}


def test_parse_fenced_json():
    assert _prompting.parse_reply('```json\n{"a": 1}\n```') == {"a": 1}


def test_parse_json_with_surrounding_prose():
    text = 'Here is your config:\n{"sim_env": "X"}\nHope that helps!'
    assert _prompting.parse_reply(text) == {"sim_env": "X"}


def test_parse_rejects_non_object():
    with pytest.raises(ValueError):
        _prompting.parse_reply("[1, 2, 3]")


def test_parse_rejects_garbage():
    with pytest.raises(ValueError):
        _prompting.parse_reply("no json here at all")


# --- prompt builder ------------------------------------------------------------

def test_system_prompt_mentions_module_enums():
    sp = _prompting.build_system_prompt()
    assert "op_module" in sp and "sim_env" in sp  # enums are grounded


def test_system_prompt_override():
    assert _prompting.build_system_prompt({"text": "CUSTOM"}) == "CUSTOM"


def test_user_prompt_includes_correction():
    up = _prompting.build_user_prompt("make an IR scenario", correction="bad op_module")
    assert "make an IR scenario" in up and "bad op_module" in up


def test_prompt_version_exposed():
    assert isinstance(_prompting.PROMPT_VERSION, str) and _prompting.PROMPT_VERSION


# --- request body contract (temperature; no live call) -------------------------
# M2.1: determinism via temperature=0 is OpenAI-compatible-only. The native
# Anthropic Messages API 400s on temperature for current models, so its body must
# NOT carry one. We capture the body by monkeypatching _http.post_json.

def _capture_body(monkeypatch, module_attr):
    """Patch providers.<module_attr>.post_json to record the body and return a
    minimal valid reply for that provider's parser."""
    captured = {}

    def fake_post_json(url, body, *, headers=None, timeout=60):
        captured["url"] = url
        captured["body"] = body
        captured["headers"] = headers
        return module_attr
    monkeypatch.setattr(providers._http, "post_json", fake_post_json)
    return captured


_OPENAI_REPLY = {"choices": [{"message": {"content": '{"sim_env": "X"}'}}]}
_ANTHROPIC_REPLY = {"content": [{"type": "text", "text": '{"sim_env": "X"}'}]}


def test_openai_compat_body_has_temperature_zero_by_default(monkeypatch):
    captured = _capture_body(monkeypatch, _OPENAI_REPLY)
    p = OpenAICompatProvider(base_url="http://x", model="m", token="t")
    out = p.generate("make a scenario")
    assert out == {"sim_env": "X"}                 # parser still returns a dict
    assert captured["body"]["temperature"] == 0    # determinism on by default


def test_openai_compat_temperature_overridable(monkeypatch):
    captured = _capture_body(monkeypatch, _OPENAI_REPLY)
    p = OpenAICompatProvider(base_url="http://x", model="m", temperature=0.7)
    p.generate("make a scenario")
    assert captured["body"]["temperature"] == 0.7


def test_anthropic_body_has_no_temperature(monkeypatch):
    # Current Claude models 400 on temperature; the Anthropic body must omit it.
    captured = _capture_body(monkeypatch, _ANTHROPIC_REPLY)
    p = AnthropicProvider(api_key="k", model="claude-haiku-4-5")
    out = p.generate("make a scenario")
    assert out == {"sim_env": "X"}
    assert "temperature" not in captured["body"]


# --- factory switch ------------------------------------------------------------

def test_factory_defaults_to_mock(monkeypatch):
    monkeypatch.delenv("COPILOT_PROVIDER", raising=False)
    assert isinstance(make_provider(), MockProvider)


def test_factory_mock_explicit():
    assert isinstance(make_provider("mock"), MockProvider)


def test_factory_hai_builds_openai_compat(monkeypatch):
    monkeypatch.setenv("HAI_BASE_URL", "http://localhost:6655")
    monkeypatch.delenv("HAI_CHAT_PATH", raising=False)
    p = make_provider("hai")
    assert isinstance(p, OpenAICompatProvider)
    assert p.chat_path == "/litellm/v1/chat/completions"


def test_factory_hai_chat_path_overridable(monkeypatch):
    # a proxy that exposes a different chat path can be pointed at via env, no code change
    monkeypatch.setenv("HAI_CHAT_PATH", "/v1/chat/completions")
    p = make_provider("hai")
    assert p.chat_path == "/v1/chat/completions"


def test_factory_anthropic_requires_key(monkeypatch):
    # no key from either env var -> must raise (ANTHROPIC_AUTH_TOKEN is a fallback)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    with pytest.raises(ValueError):
        make_provider("anthropic")


def test_factory_anthropic_accepts_auth_token_fallback(monkeypatch):
    # a proxy setup commonly sets ANTHROPIC_AUTH_TOKEN (+ ANTHROPIC_BASE_URL) instead
    # of ANTHROPIC_API_KEY; the factory must accept it and honor the base URL.
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "tok-123")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://localhost:6655/anthropic/")
    p = make_provider("anthropic")
    assert p.api_key == "tok-123"
    assert p.base_url == "http://localhost:6655/anthropic"  # trailing slash stripped


def test_factory_openai_requires_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ValueError):
        make_provider("openai")


# --- server provider policy: real keys or no server ----------------------------

def test_server_provider_rejects_mock(monkeypatch):
    from fleetpy_copilot.llm.providers import make_server_provider
    monkeypatch.setenv("COPILOT_PROVIDER", "mock")
    with pytest.raises(ValueError, match="mock"):
        make_server_provider()


def test_server_provider_rejects_unset(monkeypatch):
    from fleetpy_copilot.llm.providers import make_server_provider
    monkeypatch.delenv("COPILOT_PROVIDER", raising=False)
    with pytest.raises(ValueError, match="COPILOT_PROVIDER"):
        make_server_provider()


def test_server_provider_hai_requires_own_token(monkeypatch):
    from fleetpy_copilot.llm.providers import make_server_provider
    monkeypatch.setenv("COPILOT_PROVIDER", "hai")
    monkeypatch.delenv("HAI_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "anthropic-tok")  # must NOT satisfy hai
    with pytest.raises(ValueError, match="HAI_API_KEY"):
        make_server_provider()


def test_server_provider_hai_with_token_ok(monkeypatch):
    from fleetpy_copilot.llm.providers import make_server_provider
    monkeypatch.setenv("COPILOT_PROVIDER", "hai")
    monkeypatch.setenv("HAI_API_KEY", "hai-tok")
    p = make_server_provider()
    assert p.token == "hai-tok"


def test_hai_does_not_fall_back_to_anthropic_token(monkeypatch):
    # hai's token is its OWN credential — an Anthropic token must not leak into it
    monkeypatch.delenv("HAI_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "anthropic-secret")
    p = make_provider("hai")
    assert p.token == ""  # no cross-service fallback


# --- model selection (GUI picker support) --------------------------------------

def test_set_model_switches_active_model():
    p = OpenAICompatProvider(base_url="http://x", model="claude-haiku-4-5", token="t")
    p.set_model("claude-sonnet-4-5")
    assert p.model == "claude-sonnet-4-5"
    assert p.describe()["model"] == "claude-sonnet-4-5"


def test_parse_models_payload_openai_shape():
    from fleetpy_copilot.llm.providers import _parse_models_payload
    out = _parse_models_payload({"data": [{"id": "b"}, {"id": "a"}, {"id": "a"}]})
    assert out == ["a", "b"]  # de-duped + sorted


def test_parse_models_payload_bare_list_and_garbage():
    from fleetpy_copilot.llm.providers import _parse_models_payload
    assert _parse_models_payload({"data": ["m2", "m1"]}) == ["m1", "m2"]
    assert _parse_models_payload({"nope": 1}) == []
    assert _parse_models_payload({"data": "notalist"}) == []


def test_list_models_returns_empty_on_unreachable(monkeypatch):
    # a provider pointed at a dead endpoint must return [] (never raise) so the GUI
    # falls back to a free-text model field
    p = OpenAICompatProvider(base_url="http://127.0.0.1:1", model="m", token="t",
                             chat_path="/v1/chat/completions")
    assert p.list_models() == []


def test_factory_unknown_name_fails_loudly():
    with pytest.raises(ValueError) as exc:
        make_provider("gemini")
    assert "gemini" in str(exc.value)


def test_factory_reads_env(monkeypatch):
    monkeypatch.setenv("COPILOT_PROVIDER", "mock")
    assert isinstance(make_provider(), MockProvider)


def test_all_providers_satisfy_protocol():
    # structural check: the mock and a constructed anthropic both are Providers
    assert isinstance(MockProvider(), Provider)
    assert isinstance(AnthropicProvider(api_key="dummy"), Provider)
    assert isinstance(
        OpenAICompatProvider(base_url="http://x", model="m"), Provider
    )


# --- live contract tests (skip unless reachable) -------------------------------

def _hai_reachable() -> bool:
    """True only if a real roundtrip through the provider would actually succeed.

    Probes the **chat endpoint the provider uses, with the same auth** — NOT the bare
    root. The bare root returns 200 with no auth, so probing it gave a false "reachable"
    when the token was missing/expired, turning a should-skip into a hard FAILURE on any
    machine without the token. Here a 401/403 (missing or bad token) or an unreachable
    proxy -> skip; a 200 or a 400 (reached + authorized, just a trivial body) -> run.
    """
    import json
    import urllib.error
    import urllib.request

    base = os.environ.get("HAI_BASE_URL", "http://localhost:6655")
    token = os.environ.get("HAI_API_KEY", "")  # hai's own token — no Anthropic fallback
    if not token:
        return False  # no credential -> a live call can't authorize -> skip, don't fail
    url = f"{base}{os.environ.get('HAI_CHAT_PATH', '/litellm/v1/chat/completions')}"
    body = json.dumps({
        "model": os.environ.get("HAI_MODEL", "claude-haiku-4-5"),
        "max_tokens": 1,
        "messages": [{"role": "user", "content": "ping"}],
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {token}")
    try:
        urllib.request.urlopen(req, timeout=3)
        return True                       # authorized + answered
    except urllib.error.HTTPError as exc:
        return exc.code not in (401, 403)  # auth failure -> skip; other HTTP -> reached
    except Exception:
        return False                       # proxy down/unreachable -> skip


@pytest.mark.skipif(not _hai_reachable(), reason="hai proxy not reachable")
def test_hai_live_roundtrip():
    p = make_provider("hai")
    out = p.generate(
        "Return a JSON object with one key sim_env set to ImmediateDecisionsSimulation."
    )
    assert isinstance(out, dict)


@pytest.mark.skipif(not os.environ.get("ANTHROPIC_API_KEY"), reason="no ANTHROPIC_API_KEY")
def test_anthropic_live_roundtrip():
    p = make_provider("anthropic")
    out = p.generate("Return a JSON object: {\"sim_env\": \"ImmediateDecisionsSimulation\"}")
    assert isinstance(out, dict)


@pytest.mark.skipif(not os.environ.get("OPENAI_API_KEY"), reason="no OPENAI_API_KEY")
def test_openai_live_roundtrip():
    p = make_provider("openai")
    out = p.generate("Return a JSON object: {\"sim_env\": \"ImmediateDecisionsSimulation\"}")
    assert isinstance(out, dict)


# --- role-aware MockProvider (M2.4 reasoner) -----------------------------------

def test_mock_reason_default_is_build():
    # no plans seeded -> reason() returns a safe build plan (extractor-only behavior)
    p = MockProvider([{}])
    plan = p.reason({"user_message": "hi"})
    assert plan["intent"] == "build" and plan["run_extractor"] is True
    assert len(p.reason_calls) == 1


def test_mock_reason_pops_scripted_plans():
    p = MockProvider(
        responses=[{"sim_env": "x"}],
        plans=[{"intent": "question", "answer": "a"}, {"intent": "build"}],
    )
    assert p.reason({})["intent"] == "question"
    assert p.reason({})["intent"] == "build"
    assert p.reason({})["intent"] == "build"  # last repeats


def test_mock_generate_unaffected_by_plans():
    p = MockProvider(responses=[{"a": 1}], plans=[{"intent": "build"}])
    assert p.generate("x") == {"a": 1}


def test_real_providers_expose_reason():
    oc = OpenAICompatProvider(base_url="http://x", model="m", token="t")
    assert callable(getattr(oc, "reason", None))
    an = AnthropicProvider(api_key="k", model="m")
    assert callable(getattr(an, "reason", None))
