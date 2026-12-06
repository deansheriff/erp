"""A small Chatwoot Application API client (ADR 0038), ported from bott.

Endpoints (developers.chatwoot.com API reference):
  POST /api/v1/accounts/{account}/conversations/{conversation}/messages
  POST /api/v1/accounts/{account}/conversations/{conversation}/toggle_status
  GET  /api/v1/accounts/{account}/conversations/{conversation}
  GET  /api/v1/profile            (user tokens only)

The bot token is for the bot's replies, status changes and handoff notes. Agents' actions
use their own token. Tests swap the transport with `set_transport`; nothing reaches the
internet."""

import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

TIMEOUT_SECONDS = 10.0
STATUSES = ("open", "resolved", "pending", "snoozed")

log = logging.getLogger(__name__)
_transport: httpx.BaseTransport | None = None


def set_transport(transport: httpx.BaseTransport | None) -> None:
    """Tests answer Chatwoot's calls with an `httpx.MockTransport`."""
    global _transport  # noqa: PLW0603
    _transport = transport


class ChatwootError(Exception):
    """A failure to show a person. The message never includes Chatwoot's raw reply."""

    def __init__(self, status: int | None, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class Client:
    def __init__(self, base_url: str, account_id: int, token: str) -> None:
        self.account_id = account_id
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"api_access_token": token, "Accept": "application/json"},
            timeout=TIMEOUT_SECONDS,
            transport=_transport,
        )

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *_: object) -> None:
        self._http.close()

    def _request(self, method: str, path: str, json: dict[str, Any] | None = None) -> Any:
        try:
            resp = self._http.request(method, path, json=json)
        except httpx.ConnectError:
            try:  # one retry, on a failed connection only
                resp = self._http.request(method, path, json=json)
            except httpx.HTTPError as exc:
                raise ChatwootError(None, "Chatwoot couldn't be reached.") from exc
        except httpx.HTTPError as exc:
            log.warning(
                "chatwoot.http_error", extra={"method": method, "error": type(exc).__name__}
            )
            raise ChatwootError(None, "Chatwoot couldn't be reached.") from exc
        if resp.status_code >= 400:
            log.warning("chatwoot.bad_status", extra={"method": method, "status": resp.status_code})
            raise ChatwootError(resp.status_code, f"Chatwoot answered {resp.status_code}.")
        return resp.json() if resp.content else {}

    def _conversation(self, conversation_id: int) -> str:
        return f"/api/v1/accounts/{self.account_id}/conversations/{int(conversation_id)}"

    def send_message(self, conversation_id: int, content: str, *, private: bool = False) -> Any:
        body = {"content": content, "message_type": "outgoing", "private": private}
        return self._request("POST", f"{self._conversation(conversation_id)}/messages", body)

    def toggle_status(self, conversation_id: int, status: str) -> Any:
        if status not in STATUSES:
            raise ValueError("unknown status")
        return self._request(
            "POST", f"{self._conversation(conversation_id)}/toggle_status", {"status": status}
        )

    def get_conversation(self, conversation_id: int) -> Any:
        return self._request("GET", self._conversation(conversation_id))

    def get_profile(self) -> Any:
        return self._request("GET", "/api/v1/profile")


@dataclass(frozen=True, slots=True)
class ConnectionCheck:
    reachable: bool
    token_ok: bool
    milliseconds: int
    message: str


def check_connection(base_url: str, account_id: int, token: str) -> ConnectionCheck:
    """Is Chatwoot there, and does it accept the bot token? A bot token can't read
    /profile, so ask for a conversation that shouldn't exist: 404 means the token was
    accepted, 401 that it wasn't. (Reasonable, not a documented contract.)"""
    started = time.perf_counter()
    with httpx.Client(base_url=base_url.rstrip("/"), timeout=8.0, transport=_transport) as http:
        try:
            first = http.get("/api")
        except httpx.HTTPError:
            return ConnectionCheck(False, False, 0, "Chatwoot couldn't be reached at that URL.")
        ms = int((time.perf_counter() - started) * 1000)
        if first.status_code >= 500:
            return ConnectionCheck(False, False, ms, f"Chatwoot answered {first.status_code}.")
        try:
            probe = http.get(
                f"/api/v1/accounts/{account_id}/conversations/999999999",
                headers={"api_access_token": token},
            )
        except httpx.HTTPError:
            return ConnectionCheck(True, False, ms, "Chatwoot stopped answering during the test.")
    if probe.status_code in (200, 404):
        return ConnectionCheck(True, True, ms, "Bot token accepted.")
    if probe.status_code in (401, 403):
        return ConnectionCheck(
            True, False, ms, "Chatwoot refused the bot token, or the account id."
        )
    return ConnectionCheck(
        True, False, ms, f"Chatwoot answered {probe.status_code} to the token check."
    )
