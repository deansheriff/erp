"""A small Chatwoot Application API client (ADR 0038), ported from bott.

Endpoints (developers.chatwoot.com API reference):
  POST /api/v1/accounts/{account}/conversations/{conversation}/messages
  POST /api/v1/accounts/{account}/conversations/{conversation}/toggle_status
  POST /api/v1/accounts/{account}/conversations/{conversation}/assignments
  GET  /api/v1/accounts/{account}/conversations/{conversation}
  GET  /api/v1/profile            (user tokens only)

The bot token is for the bot's replies, status changes and handoff notes. Agents' actions
use their own token. Tests swap the transport with `set_transport`; nothing reaches the
internet."""

import logging
import time
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlencode, urlsplit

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

    def _request(
        self,
        method: str,
        path: str,
        json: dict[str, Any] | None = None,
        *,
        form: dict[str, str] | None = None,
        files: list[tuple[str, tuple[str, bytes, str]]] | None = None,
    ) -> Any:
        try:
            resp = self._http.request(method, path, json=json, data=form, files=files)
        except httpx.ConnectError:
            try:  # one retry, on a failed connection only
                resp = self._http.request(method, path, json=json, data=form, files=files)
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

    def send_file(
        self,
        conversation_id: int,
        content: str,
        file: tuple[str, bytes, str],
        *,
        private: bool = False,
    ) -> Any:
        """A message with one file: (name, bytes, media type). ADR 0042, 19b."""
        form = {
            "content": content,
            "message_type": "outgoing",
            "private": "true" if private else "false",
        }
        return self._request(
            "POST",
            f"{self._conversation(conversation_id)}/messages",
            form=form,
            files=[("attachments[]", file)],
        )

    def send_template(self, conversation_id: int, content: str, params: dict[str, Any]) -> Any:
        """A WhatsApp template (ADR 0042, 19c). `content` is the finished text, for the
        chat; `params` names the template and fills its blanks."""
        body = {
            "content": content,
            "message_type": "outgoing",
            "private": False,
            "template_params": params,
        }
        return self._request("POST", f"{self._conversation(conversation_id)}/messages", body)

    def toggle_status(self, conversation_id: int, status: str) -> Any:
        if status not in STATUSES:
            raise ValueError("unknown status")
        return self._request(
            "POST", f"{self._conversation(conversation_id)}/toggle_status", {"status": status}
        )

    def assign_team(self, conversation_id: int, team_id: int) -> Any:
        """ADR 0039: a handoff goes to the branch's team. Some Chatwoot versions refuse
        this for an agent bot; the caller notes it."""
        return self._request(
            "POST", f"{self._conversation(conversation_id)}/assignments", {"team_id": int(team_id)}
        )

    def assign_agent(self, conversation_id: int, agent_id: int | None) -> Any:
        """To one Chatwoot user, or to nobody (Chatwoot takes 0 for that)."""
        return self._request(
            "POST",
            f"{self._conversation(conversation_id)}/assignments",
            {"assignee_id": int(agent_id or 0)},
        )

    def get_conversation(self, conversation_id: int) -> Any:
        return self._request("GET", self._conversation(conversation_id))

    def get_profile(self) -> Any:
        return self._request("GET", "/api/v1/profile")

    # Customer conversations (ADR 0042) read with an administrator's token.

    def list_inboxes(self) -> list[dict[str, Any]]:
        data = self._request("GET", f"/api/v1/accounts/{self.account_id}/inboxes")
        payload = data.get("payload") if isinstance(data, dict) else data
        return [i for i in payload or [] if isinstance(i, dict)]

    def list_conversations(self, inbox_id: int, page: int) -> list[dict[str, Any]]:
        """One page (25) of an inbox's chats, every status and assignee, the most
        recently active first."""
        query = urlencode(
            {
                "inbox_id": int(inbox_id),
                "status": "all",
                "assignee_type": "all",
                "sort_by": "last_activity_at_desc",
                "page": int(page),
            }
        )
        data = self._request("GET", f"/api/v1/accounts/{self.account_id}/conversations?{query}")
        inner = data.get("data") if isinstance(data, dict) else None
        payload = inner.get("payload") if isinstance(inner, dict) else None
        return [c for c in payload or [] if isinstance(c, dict)]

    def list_messages(
        self, conversation_id: int, before: int | None = None
    ) -> list[dict[str, Any]]:
        """Up to 20 messages, oldest first, ending just before message `before`."""
        path = f"{self._conversation(conversation_id)}/messages"
        if before is not None:
            path += f"?{urlencode({'before': int(before)})}"
        data = self._request("GET", path)
        payload = data.get("payload") if isinstance(data, dict) else None
        return [m for m in payload or [] if isinstance(m, dict)]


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


@dataclass(frozen=True, slots=True)
class Fetched:
    data: bytes
    content_type: str | None
    filename: str


def fetch(url: str, allowed_hosts: set[str], max_bytes: int) -> Fetched:
    """A file a customer sent (their transfer receipt). Only from Chatwoot's own address
    (it may then redirect to its storage over https), and no more than `max_bytes`."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or (parts.hostname or "") not in allowed_hosts:
        raise ChatwootError(None, "The file isn't on Chatwoot.")
    try:
        with (
            httpx.Client(timeout=20.0, transport=_transport, follow_redirects=True) as http,
            http.stream("GET", url) as response,
        ):
            if response.status_code >= 400:
                raise ChatwootError(response.status_code, "Chatwoot didn't return the file.")
            if any(r.url.scheme != "https" for r in response.history[1:]) or (
                response.history and response.url.scheme != "https"
            ):
                raise ChatwootError(None, "The file was redirected somewhere unsafe.")
            chunks, size = [], 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > max_bytes:
                    raise ChatwootError(None, "The file is too large.")
                chunks.append(chunk)
            name = PurePosixPath(response.url.path).name or "transfer-receipt"
            return Fetched(b"".join(chunks), response.headers.get("content-type"), name[:120])
    except httpx.HTTPError as exc:
        raise ChatwootError(None, "Chatwoot couldn't be reached.") from exc
