"""Tests for the stdlib .env loader (llm/_env.py)."""
import os

from fleetpy_copilot.llm._env import parse_env, load_dotenv


def test_parse_basic():
    env = parse_env("A=1\nB=two\n# comment\n\nC = spaced ")
    assert env == {"A": "1", "B": "two", "C": "spaced"}


def test_parse_quotes_and_export():
    env = parse_env('export HAI_API_KEY="tok-123"\nX=\'y\'\n')
    assert env["HAI_API_KEY"] == "tok-123"
    assert env["X"] == "y"


def test_parse_value_with_equals_and_url():
    env = parse_env("ANTHROPIC_BASE_URL=http://localhost:6655/anthropic/\nK=a=b=c")
    assert env["ANTHROPIC_BASE_URL"] == "http://localhost:6655/anthropic/"
    assert env["K"] == "a=b=c"  # only the first '=' splits


def test_load_dotenv_missing_file_is_noop(tmp_path):
    assert load_dotenv(str(tmp_path / "nope.env")) == {}


def test_load_dotenv_applies_and_respects_precedence(tmp_path, monkeypatch):
    p = tmp_path / ".env"
    p.write_text("HAI_API_KEY=from-file\nHAI_MODEL=claude-haiku-4-5\n")
    monkeypatch.delenv("HAI_API_KEY", raising=False)
    monkeypatch.setenv("HAI_MODEL", "already-set")  # real env should win by default

    applied = load_dotenv(str(p))
    assert "HAI_API_KEY" in applied and os.environ["HAI_API_KEY"] == "from-file"
    # existing env var not overwritten
    assert "HAI_MODEL" not in applied and os.environ["HAI_MODEL"] == "already-set"


def test_load_dotenv_override(tmp_path, monkeypatch):
    p = tmp_path / ".env"
    p.write_text("HAI_MODEL=from-file\n")
    monkeypatch.setenv("HAI_MODEL", "already-set")
    load_dotenv(str(p), override=True)
    assert os.environ["HAI_MODEL"] == "from-file"
