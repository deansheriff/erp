"""OpenAI's Chat Completions API over REST (ADR 0035): a strict JSON schema response
format; refusals reported. Also a conversation with function tools for the restaurant
chat bot (ADR 0038)."""

import json
from typing import Any

import httpx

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

URL = "https://api.openai.com/v1/chat/completions"


class OpenAIProvider:
    def __init__(self, api_key: str, model: str, client: httpx.Client | None = None) -> None:
        self.api_key, self.model = api_key, model
        self.client = client  # tests inject one; otherwise one per request

    def _post(self, url: str, *, json: dict[str, Any], headers: dict[str, str]) -> httpx.Response:
        if self.client is not None:
            return self.client.post(url, json=json, headers=headers)
        with httpx.Client(timeout=TIMEOUT_SECONDS) as client:
            return client.post(url, json=json, headers=headers)

    def generate(self, *, system: str, prompt: str, schema: dict[str, Any], name: str) -> Reply:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": name, "schema": schema, "strict": True},
            },
            "max_completion_tokens": MAX_TOKENS,
        }
        try:
            response = self._post(
                URL, json=body, headers={"Authorization": f"Bearer {self.api_key}"}
            )
        except httpx.HTTPError as exc:
            raise ProviderError("The provider couldn't be reached. Try again shortly.") from exc
        if response.status_code != 200:
            raise ProviderError(http_problem(response.status_code))
        try:
            payload = response.json()
            choice = payload["choices"][0]
            message = choice["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("The provider's reply couldn't be read.") from exc
        usage = payload.get("usage") or {}
        tokens = (int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0))
        if message.get("refusal") or choice.get("finish_reason") == "content_filter":
            return Reply(None, *tokens, refused=True)
        if choice.get("finish_reason") == "length":
            raise ProviderError("The reply was too long and was cut off. Try a narrower request.")
        try:
            data = json.loads(message.get("content") or "")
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
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, *to_wire(messages)],
            "max_completion_tokens": max_tokens,
        }
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]
        elif json_reply:
            body["response_format"] = {"type": "json_object"}
        try:
            response = self._post(
                URL, json=body, headers={"Authorization": f"Bearer {self.api_key}"}
            )
        except httpx.HTTPError as exc:
            raise ProviderError("The provider couldn't be reached. Try again shortly.") from exc
        if response.status_code != 200:
            raise ProviderError(http_problem(response.status_code))
        try:
            payload = response.json()
            choice = payload["choices"][0]
            message = choice["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("The provider's reply couldn't be read.") from exc
        usage = payload.get("usage") or {}
        tokens = (int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0))
        model = str(payload.get("model") or self.model)
        if message.get("refusal") or choice.get("finish_reason") == "content_filter":
            return Turn(None, (), *tokens, model=model, refused=True)
        if choice.get("finish_reason") == "length":
            raise ProviderError("The reply was too long and was cut off.")
        calls = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            try:
                args = json.loads(function.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(
                ToolCall(
                    str(call.get("id") or ""),
                    str(function.get("name") or ""),
                    args if isinstance(args, dict) else {},
                )
            )
        return Turn(message.get("content") or None, tuple(calls), *tokens, model=model)


def to_wire(messages: list[Message]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
        elif m["role"] == "assistant" and m.get("tool_calls"):
            out.append(
                {
                    "role": "assistant",
                    "content": m.get("content") or None,
                    "tool_calls": [
                        {
                            "id": c.id,
                            "type": "function",
                            "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                        }
                        for c in m["tool_calls"]
                    ],
                }
            )
        elif m["role"] == "user" and m.get("attachments"):
            parts: list[dict[str, Any]] = [
                {"type": "text", "text": m.get("content") or "(see the files)"}
            ]
            for a in m["attachments"]:
                url = f"data:{a['mime']};base64,{a['data']}"
                if a["mime"] == "application/pdf":
                    parts.append(
                        {
                            "type": "file",
                            "file": {"filename": a.get("name", "file.pdf"), "file_data": url},
                        }
                    )
                else:
                    parts.append({"type": "image_url", "image_url": {"url": url}})
            out.append({"role": "user", "content": parts})
        elif m.get("content"):
            out.append({"role": m["role"], "content": m["content"]})
    return out
