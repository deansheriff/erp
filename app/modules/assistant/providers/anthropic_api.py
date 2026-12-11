"""Claude through the official Anthropic SDK (ADR 0035): structured JSON output, the
server-side refusal fallback on the models that take it, and refusals reported. Also a
conversation with tools for the restaurant chat bot (ADR 0038): tool_use blocks out,
tool_result blocks back, and the assistant's content resent unchanged."""

import json
from typing import Any

import anthropic

from app.modules.assistant.providers import (
    CONVERSE_MAX_TOKENS,
    MAX_TOKENS,
    TIMEOUT_SECONDS,
    Message,
    ProviderError,
    Reply,
    ToolCall,
    ToolSpec,
    Turn,
    http_problem,
)

# Models that accept the server-side refusal fallback (`fallbacks: "default"`).
FALLBACK_MODELS = frozenset(
    {
        "claude-fable-5-2",
        "claude-fable-5-1",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-5",
    }
)
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider:
    def __init__(self, api_key: str, model: str, client: anthropic.Anthropic | None = None) -> None:
        self.model = model
        self.client = client or anthropic.Anthropic(
            api_key=api_key, timeout=TIMEOUT_SECONDS, max_retries=2
        )

    def _create(self, **request: Any) -> Any:
        if self.model in FALLBACK_MODELS:
            return self.client.beta.messages.create(
                **request, betas=[FALLBACK_BETA], fallbacks="default"
            )
        return self.client.messages.create(**request)

    def generate(self, *, system: str, prompt: str, schema: dict[str, Any], name: str) -> Reply:
        del name  # Anthropic's schema output needs no name
        try:
            response = self._create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={"format": {"type": "json_schema", "schema": schema}},
            )
        except anthropic.APIStatusError as exc:
            raise ProviderError(http_problem(exc.status_code)) from exc
        except anthropic.APIConnectionError as exc:  # includes timeouts
            raise ProviderError("The provider couldn't be reached. Try again shortly.") from exc
        usage = response.usage
        tokens = (int(usage.input_tokens or 0), int(usage.output_tokens or 0))
        if response.stop_reason == "refusal":
            return Reply(None, *tokens, refused=True)
        if response.stop_reason == "max_tokens":
            raise ProviderError("The reply was too long and was cut off. Try a narrower request.")
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProviderError("The provider's reply couldn't be read.") from exc
        return Reply(data if isinstance(data, dict) else None, *tokens)

    def converse(
        self,
        *,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec] | None = None,
        json_reply: bool = False,
        max_tokens: int = CONVERSE_MAX_TOKENS,
    ) -> Turn:
        del json_reply  # the prompt asks for JSON; the reply is parsed leniently
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": to_wire(messages),
        }
        if tools:
            request["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters}
                for t in tools
            ]
        try:
            response = self._create(**request)
        except anthropic.APIStatusError as exc:
            raise ProviderError(http_problem(exc.status_code)) from exc
        except anthropic.APIConnectionError as exc:  # includes timeouts
            raise ProviderError("The provider couldn't be reached. Try again shortly.") from exc
        usage = response.usage
        tokens = (int(usage.input_tokens or 0), int(usage.output_tokens or 0))
        if response.stop_reason == "refusal":
            return Turn(None, (), *tokens, model=response.model or self.model, refused=True)
        if response.stop_reason == "max_tokens":
            raise ProviderError("The reply was too long and was cut off.")
        calls = tuple(
            ToolCall(b.id, b.name, dict(b.input) if isinstance(b.input, dict) else {})
            for b in response.content
            if b.type == "tool_use"
        )
        text = "".join(b.text for b in response.content if b.type == "text") or None
        return Turn(
            text,
            calls,
            *tokens,
            model=response.model or self.model,
            raw=list(response.content) if calls else None,
        )


def to_wire(messages: list[Message]) -> list[dict[str, Any]]:
    """Neutral messages to Anthropic's: an assistant turn that called tools is resent as
    its own content blocks; consecutive tool results go back in one user message."""
    out: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []

    def flush() -> None:
        if results:
            out.append({"role": "user", "content": list(results)})
            results.clear()

    for m in messages:
        if m["role"] == "tool":
            results.append(
                {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
            )
            continue
        flush()
        if m["role"] == "assistant":
            if m.get("raw") is not None:
                out.append({"role": "assistant", "content": m["raw"]})
            elif m.get("tool_calls"):
                blocks: list[dict[str, Any]] = (
                    [{"type": "text", "text": m["content"]}] if m.get("content") else []
                )
                blocks += [
                    {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
                    for c in m["tool_calls"]
                ]
                out.append({"role": "assistant", "content": blocks})
            elif m.get("content"):
                out.append({"role": "assistant", "content": m["content"]})
        elif m.get("attachments"):
            files: list[dict[str, Any]] = [
                {
                    "type": "document" if a["mime"] == "application/pdf" else "image",
                    "source": {"type": "base64", "media_type": a["mime"], "data": a["data"]},
                }
                for a in m["attachments"]
            ]
            files.append({"type": "text", "text": m.get("content") or "(see the files)"})
            out.append({"role": "user", "content": files})
        elif m.get("content"):
            out.append({"role": "user", "content": m["content"]})
    flush()
    if out and out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": "(earlier in the conversation)"})
    return out
