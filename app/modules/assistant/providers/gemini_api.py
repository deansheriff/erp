"""Google Gemini's generateContent API over REST (ADR 0035): a JSON response with a
schema; safety blocks reported as refusals. Also a conversation with function calling
for the restaurant chat bot (ADR 0038): the model's content is resent unchanged, so its
thought signatures survive, and tool results go back together in one user turn."""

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

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
BLOCKED = frozenset({"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"})


class GeminiProvider:
    def __init__(self, api_key: str, model: str, client: httpx.Client | None = None) -> None:
        self.api_key, self.model = api_key, model
        self.client = client  # tests inject one; otherwise one per request

    def _post(self, url: str, *, json: dict[str, Any], headers: dict[str, str]) -> httpx.Response:
        if self.client is not None:
            return self.client.post(url, json=json, headers=headers)
        with httpx.Client(timeout=TIMEOUT_SECONDS) as client:
            return client.post(url, json=json, headers=headers)

    def generate(self, *, system: str, prompt: str, schema: dict[str, Any], name: str) -> Reply:
        del name
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
                "maxOutputTokens": MAX_TOKENS,
            },
        }
        try:
            response = self._post(
                URL.format(model=self.model),
                json=body,
                headers={"x-goog-api-key": self.api_key},
            )
        except httpx.HTTPError as exc:
            raise ProviderError("The provider couldn't be reached. Try again shortly.") from exc
        if response.status_code != 200:
            raise ProviderError(http_problem(response.status_code))
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError("The provider's reply couldn't be read.") from exc
        usage = payload.get("usageMetadata") or {}
        tokens = (
            int(usage.get("promptTokenCount") or 0),
            int(usage.get("candidatesTokenCount") or 0),
        )
        candidates = payload.get("candidates") or []
        blocked = (payload.get("promptFeedback") or {}).get("blockReason")
        if blocked or not candidates or candidates[0].get("finishReason") in BLOCKED:
            return Reply(None, *tokens, refused=True)
        if candidates[0].get("finishReason") == "MAX_TOKENS":
            raise ProviderError("The reply was too long and was cut off. Try a narrower request.")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        try:
            data = json.loads("".join(p.get("text", "") for p in parts))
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
        config: dict[str, Any] = {"maxOutputTokens": max_tokens}
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": to_wire(messages),
            "generationConfig": config,
        }
        if tools:
            declarations = []
            for t in tools:
                declaration: dict[str, Any] = {"name": t.name, "description": t.description}
                if (t.parameters or {}).get("properties"):
                    declaration["parametersJsonSchema"] = t.parameters
                declarations.append(declaration)
            body["tools"] = [{"functionDeclarations": declarations}]
        elif json_reply:  # JSON together with function calling isn't documented
            config["responseMimeType"] = "application/json"
        try:
            response = self._post(
                URL.format(model=self.model), json=body, headers={"x-goog-api-key": self.api_key}
            )
        except httpx.HTTPError as exc:
            raise ProviderError("The provider couldn't be reached. Try again shortly.") from exc
        if response.status_code != 200:
            raise ProviderError(http_problem(response.status_code))
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError("The provider's reply couldn't be read.") from exc
        usage = payload.get("usageMetadata") or {}
        tokens = (  # thinking tokens are billed as output
            int(usage.get("promptTokenCount") or 0),
            int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0),
        )
        model = str(payload.get("modelVersion") or self.model)
        candidates = payload.get("candidates") or []
        blocked = (payload.get("promptFeedback") or {}).get("blockReason")
        if blocked or not candidates or candidates[0].get("finishReason") in BLOCKED:
            return Turn(None, (), *tokens, model=model, refused=True)
        if candidates[0].get("finishReason") == "MAX_TOKENS":
            raise ProviderError("The reply was too long and was cut off.")
        content = candidates[0].get("content") or {}
        parts = content.get("parts") or []
        text = "".join(p.get("text", "") for p in parts if "text" in p and not p.get("thought"))
        calls = tuple(
            ToolCall(
                str(p["functionCall"].get("id") or f"call_{i}"),
                str(p["functionCall"].get("name") or ""),
                dict(p["functionCall"].get("args") or {}),
            )
            for i, p in enumerate(parts)
            if isinstance(p.get("functionCall"), dict)
        )
        return Turn(text or None, calls, *tokens, model=model, raw=content if calls else None)


def to_wire(messages: list[Message]) -> list[dict[str, Any]]:
    contents: list[dict[str, Any]] = []
    responses: list[dict[str, Any]] = []

    def flush() -> None:
        if responses:
            contents.append({"role": "user", "parts": list(responses)})
            responses.clear()

    def add_text(role: str, text: str) -> None:
        last = contents[-1] if contents else None
        if last is not None and last["role"] == role and all("text" in p for p in last["parts"]):
            last["parts"].append({"text": text})
        else:
            contents.append({"role": role, "parts": [{"text": text}]})

    for m in messages:
        if m["role"] == "tool":
            try:
                result = json.loads(m.get("content") or "{}")
            except json.JSONDecodeError:
                result = {"result": m.get("content")}
            if not isinstance(result, dict):
                result = {"result": result}
            responses.append(
                {"functionResponse": {"name": m.get("name") or "tool", "response": result}}
            )
            continue
        flush()
        if m["role"] == "assistant":
            if isinstance(m.get("raw"), dict):
                contents.append(m["raw"])
            elif m.get("tool_calls"):
                parts: list[dict[str, Any]] = [{"text": m["content"]}] if m.get("content") else []
                parts += [
                    {"functionCall": {"name": c.name, "args": c.arguments}} for c in m["tool_calls"]
                ]
                contents.append({"role": "model", "parts": parts})
            elif m.get("content"):
                add_text("model", m["content"])
        elif m.get("attachments"):
            parts = [
                {"inline_data": {"mime_type": a["mime"], "data": a["data"]}}
                for a in m["attachments"]
            ]
            parts.append({"text": m.get("content") or "(see the files)"})
            contents.append({"role": "user", "parts": parts})
        elif m.get("content"):
            add_text("user", m["content"])
    flush()
    if contents and contents[0]["role"] != "user":
        contents.insert(0, {"role": "user", "parts": [{"text": "(earlier in the conversation)"}]})
    return contents
