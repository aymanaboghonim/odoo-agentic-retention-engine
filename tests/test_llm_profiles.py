"""LLM profiles (#259, ADR-0043): one setting picks provider, model, effort, prompt and price."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest

from engine.proposal import ProposalSettings
from engine.proposal_provider import (
    CLAUDE_SYSTEM,
    CLIENTS,
    DEFAULT_PROFILE,
    PROFILES,
    PROFILES_PATH,
    RELEASED,
    SCHEMA,
    AnthropicClient,
    OpenAIClient,
    get_profile,
    load_profiles,
    make_client,
    profile_from_env,
)

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT = json.loads(PROFILES_PATH.read_text(encoding="utf-8"))
HAIKU = get_profile("claude-haiku-low")
LUNA = get_profile("luna-low")


def test_haiku_is_the_default_and_luna_the_released_backup() -> None:
    assert RELEASED == {"claude-haiku-low", "luna-low"}  # ADR-0044
    for env in ({}, {"LLM_PROFILE": ""}, {"LLM_PROFILE": " claude-haiku-low "}):
        assert profile_from_env(env) is DEFAULT_PROFILE is HAIKU
    assert (HAIKU.provider, HAIKU.model) == ("anthropic", "claude-haiku-5-5")
    assert profile_from_env({"LLM_PROFILE": "luna-low"}) is LUNA
    assert (LUNA.provider, LUNA.model) == ("openai", "gpt-6-luna")


def test_the_runtime_refuses_unknown_and_unreleased_profiles() -> None:
    with pytest.raises(ValueError, match="unknown LLM profile"):
        profile_from_env({"LLM_PROFILE": "gpt-6-luna"})
    for name in set(PROFILES) - RELEASED:
        with pytest.raises(ValueError, match="not released"):
            ProposalSettings.from_env(
                {
                    "PROPOSAL_SYNTHETIC_ONLY": "YES",
                    "PROPOSAL_BUDGET_USD": "0.05",
                    "PROPOSAL_INPUT_TOKEN_LIMIT": "4000",
                    "PROPOSAL_OUTPUT_TOKEN_LIMIT": "8192",
                    "LLM_PROFILE": name,
                }
            )


def test_a_bad_row_stops_startup() -> None:
    def broken(**row: object) -> dict[str, Any]:
        document = copy.deepcopy(DOCUMENT)
        document["profiles"]["luna-low"].update(row)
        return document

    with pytest.raises(ValueError, match="unknown provider"):
        load_profiles(broken(provider="other"))
    with pytest.raises(ValueError, match="unknown prompt"):
        load_profiles(broken(prompt="other"))
    with pytest.raises(ValueError, match="does not exist"):
        load_profiles({**DOCUMENT, "released": [*DOCUMENT["released"], "other"]})
    with pytest.raises(ValueError, match="must be released"):
        load_profiles({**DOCUMENT, "default": "claude-haiku-medium"})


def test_settings_take_the_price_from_the_profile() -> None:
    env = {
        "PROPOSAL_SYNTHETIC_ONLY": "YES",
        "PROPOSAL_BUDGET_USD": "0.05",
        "PROPOSAL_INPUT_TOKEN_LIMIT": "4000",
        "PROPOSAL_OUTPUT_TOKEN_LIMIT": "8192",
    }
    assert ProposalSettings.from_env(env).rate.provenance == DEFAULT_PROFILE.rate_source
    settings = ProposalSettings.from_env(env, profile=LUNA)  # evaluations only
    assert settings.profile is LUNA and settings.rate.provenance.startswith("F-005")
    # A rate below the profile's price would under-reserve the budget.
    dearer = replace(LUNA, output_usd_per_million=Decimal("1"))
    with pytest.raises(ValueError, match="conservatively cover"):
        replace(settings, profile=dearer)


def test_the_factory_builds_the_profile_adapter_with_its_own_key() -> None:
    env = {"OPENAI_API_KEY": "openai-key", "ANTHROPIC_API_KEY": "anthropic-key"}
    luna, haiku = make_client(LUNA, env), make_client(HAIKU, env)
    assert isinstance(luna, OpenAIClient) and luna._key == "openai-key"
    assert isinstance(haiku, AnthropicClient) and haiku._key == "anthropic-key"
    with pytest.raises(ValueError, match="key"):
        make_client(HAIKU, {"OPENAI_API_KEY": "openai-key"})
    with pytest.raises(ValueError, match="another provider"):
        OpenAIClient("key", HAIKU)


def test_the_luna_request_did_not_change() -> None:
    """The digest was taken from the adapter before profiles existed (main at eeeff39)."""
    body = OpenAIClient("fake", LUNA)._body({"request": "hello", "language": "en"})
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False).encode()
    assert (
        hashlib.sha256(canonical).hexdigest()
        == "aac2f483d8505f29212f659ec1265db161f21b253be608f182500bfa4c454eb1"
    )


def test_anthropic_adapter_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    client = AnthropicClient("fake", HAIKU)
    requests: list[tuple[str, dict[str, object]]] = []
    answer: dict[str, object] = {
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 23, "output_tokens": 14},
        "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": "{}"}],
    }

    def post(path: str, body: dict[str, object]) -> dict[str, object]:
        requests.append((path, body))
        return {"input_tokens": 23} if path else answer

    monkeypatch.setattr(client, "_post", post)
    payload: Mapping[str, object] = {"request": "مرحبا"}
    assert client.count_tokens(payload) == 23
    result = client.generate(payload, 30)
    assert (result.text, result.input_tokens, result.output_tokens) == ("{}", 23, 14)
    assert result.complete

    (count_path, count_body), (_, body) = requests
    assert count_path == "/count_tokens" and "max_tokens" not in count_body
    assert body["max_tokens"] == 30 and body["system"] == CLAUDE_SYSTEM
    assert body["output_config"] == {
        "effort": "low",
        "format": {"type": "json_schema", "schema": SCHEMA},
    }
    content = cast(list[dict[str, str]], body["messages"])[0]["content"]
    assert content.startswith("<input>\n") and "مرحبا" in content
    # Haiku 5.5 rejects non-default sampling values (F-116).
    assert not {"temperature", "top_p", "top_k", "tools"} & set(body)

    # A refusal or a length stop is HTTP 200, and a tool call is never an answer.
    incomplete: tuple[dict[str, object], ...] = (
        {"stop_reason": "refusal"},
        {"stop_reason": "max_tokens"},
        {"content": []},
        {"content": [{"type": "text", "text": "{}"}, {"type": "tool_use"}]},
    )
    for change in incomplete:
        before = dict(answer)
        answer.update(change)
        assert client.generate(payload, 30).complete is False
        answer.clear()
        answer.update(before)


def test_only_the_adapter_module_names_a_vendor_client_or_key() -> None:
    """Switching provider must stay a setting: no caller builds a vendor's client itself."""
    names = [client.__name__ for client in (OpenAIClient, AnthropicClient)]
    names += [profile.key_env for profile in PROFILES.values()]
    assert set(CLIENTS) == {"openai", "anthropic"}
    for path in (ROOT / "src" / "engine").glob("*.py"):
        if path.name != "proposal_provider.py":
            text = path.read_text(encoding="utf-8")
            assert not [name for name in names if name in text], path.name
