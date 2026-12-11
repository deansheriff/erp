"""Model providers for the assistant (ADR 0035): one interface, one adapter each for
Anthropic, OpenAI and Gemini. Every adapter asks for JSON matching a schema and reports
refusals; tests swap in a fake with `set_provider`."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

TIMEOUT_SECONDS = 120.0
MAX_TOKENS = 16000


@dataclass(frozen=True, slots=True)
class Reply:
    data: dict[str, Any] | None  # the JSON reply; None when refused
    input_tokens: int = 0
    output_tokens: int = 0
    refused: bool = False


class ProviderError(Exception):
    """A failure to show the person. `message` never includes the provider's raw error."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """A tool the model may call (the restaurant chat bot, ADR 0038)."""

    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema of the arguments


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Turn:
    """One model turn in a conversation with tools: its text, the tools it asked for, the
    tokens it used and, in `raw`, what the provider needs back unchanged on the next turn
    (Anthropic's content blocks, Gemini's content with thought signatures)."""

    text: str | None
    tool_calls: tuple[ToolCall, ...] = ()
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    raw: Any = None
    refused: bool = False


# Messages for `converse` are provider-neutral dicts:
#   {"role": "user", "content": str,
#    "attachments": [{"mime": str, "data": base64 str, "name": str}]}  (optional: images
#    and PDFs the model reads itself; ADR 0041)
#   {"role": "assistant", "content": str | None, "tool_calls": [ToolCall], "raw": Any}
#   {"role": "tool", "tool_call_id": str, "name": str, "content": str (JSON)}
Message = dict[str, Any]
CONVERSE_MAX_TOKENS = 8000  # adaptive thinking counts against it on Anthropic models


class Provider(Protocol):
    def generate(self, *, system: str, prompt: str, schema: dict[str, Any], name: str) -> Reply: ...

    def converse(
        self,
        *,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec] | None = None,
        json_reply: bool = False,
        max_tokens: int = CONVERSE_MAX_TOKENS,
    ) -> Turn:
        """One turn of a conversation that may call tools (ADR 0038). `json_reply` asks
        for a JSON object where the provider can enforce it without tools; the prompt
        must ask for JSON too."""
        ...


Factory = Callable[[str, str, str], Provider]  # (provider, model, api key) -> Provider
_override: Provider | None = None


def set_provider(provider: Provider | None) -> None:
    """Tests use a fake provider; nothing reaches the internet."""
    global _override  # noqa: PLW0603
    _override = provider


def build(provider: str, model: str, api_key: str) -> Provider:
    if _override is not None:
        return _override
    if provider == "anthropic":
        from app.modules.assistant.providers.anthropic_api import AnthropicProvider  # noqa: PLC0415

        return AnthropicProvider(api_key, model)
    if provider == "openai":
        from app.modules.assistant.providers.openai_api import OpenAIProvider  # noqa: PLC0415

        return OpenAIProvider(api_key, model)
    if provider == "gemini":
        from app.modules.assistant.providers.gemini_api import GeminiProvider  # noqa: PLC0415

        return GeminiProvider(api_key, model)
    raise ProviderError("Choose a provider in the assistant settings.")


def http_problem(status: int) -> str:
    """A message for an HTTP status from a provider."""
    if status in (401, 403):
        return "The provider refused the API key. Check it in the assistant settings."
    if status == 404:
        return "The provider doesn't recognise that model. Check it in the assistant settings."
    if status == 429:
        return "The provider is busy or the account's limit is reached. Try again shortly."
    if status >= 500:
        return "The provider had a problem. Try again shortly."
    return "The provider couldn't handle this request."
