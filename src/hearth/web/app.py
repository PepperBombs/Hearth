"""The HTTP surface: who may ask, what may be asked, and nothing about contents.

A request passes Host, Fetch-Metadata, Origin, size, type and session
checks, in that order, before any handler runs.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from collections.abc import Awaitable, Callable, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl

from ..client import until
from ..protocol import ProtocolError, decode_payload
from .ember import Ember, Turn
from .errors import WebError, need
from .login import Session, Sessions
from .owner import READ_SECONDS, Json, Owner, limit_of
from .static import Files

API = "/api/v1"
COOKIE = "hearth_session"
MAX_BODY = 512 * 1024
BODY_SECONDS = 15.0
KEEP_ALIVE_SECONDS = 15.0
MAX_TURNS = 8
STATUS_THREADS = 4

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self';"
    " connect-src 'self'; manifest-src 'self'; form-action 'self'; base-uri 'none';"
    " frame-ancestors 'none'; require-trusted-types-for 'script'; trusted-types 'none'"
)
SECURITY_HEADERS = [
    (b"cache-control", b"no-store"),
    (b"content-security-policy", CSP.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
]

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]


@dataclass
class Call:
    """A request that passed every check."""

    query: dict[str, str]
    body: Json
    ids: list[str]


@dataclass
class Answer:
    status: int = 200
    body: Json | None = None
    headers: list[tuple[bytes, bytes]] = field(default_factory=list)
    kind: str = "application/json"
    data: bytes | None = None


@dataclass(frozen=True)
class Route:
    method: str
    pattern: str
    run: Callable[[Call], Json | None]
    query: frozenset[str] = frozenset()
    status: int = 200
    ember: bool = False
    withdraws: bool = False  # may take from Ember what it was allowed to read


_IDS = {
    "{memory}": "(mem_[0-9a-f]{32})",
    "{grant}": "(grt_[0-9a-f]{32})",
    "{request}": "(acc_[0-9a-f]{32})",
    "{proposal}": "(prp_[0-9a-f]{32})",
    "{agent}": "(agt_[0-9a-f]{32})",
    "{conversation}": "(conv_[0-9a-f]{32})",
}


def _compiled(pattern: str) -> re.Pattern[str]:
    for name, expression in _IDS.items():
        pattern = pattern.replace(name, expression)
    return re.compile(pattern)


def _version(call: Call) -> int | None:
    text = call.query.get("version")
    if text is None:
        return None
    need(text.isascii() and text.isdigit() and 0 < len(text) < 10)
    return int(text)


def routes(owner: Owner, ember: Ember) -> list[Route]:
    paged = frozenset({"limit", "cursor"})
    asking = ThreadPoolExecutor(STATUS_THREADS, "health")

    def status(_: Call) -> Json:
        """Both are asked at the same time, so neither adds to the other's silence."""
        told = asking.submit(ember.status)
        core = owner.core.status()
        chat, model = told.result()
        return {"dev_fixture": False, "core": core, "ember": chat, "model": model}

    return [
        Route("GET", "/status", status),
        Route("GET", "/scopes", lambda c: owner.scopes(c.query), paged),
        Route("GET", "/agents", lambda c: owner.agents(c.query), paged),
        Route("POST", "/agents/{agent}/proposing", lambda c: owner.proposing(c.ids[0], c.body)),
        Route("POST", "/agents/{agent}/requesting", lambda c: owner.requesting(c.ids[0], c.body)),
        Route(
            "POST", "/agents/{agent}/disable", lambda c: owner.disable(c.ids[0], c.body),
            withdraws=True,
        ),
        Route(
            "GET", "/proposals", lambda c: owner.proposals(c.query), paged | {"state", "agent_id"},
        ),
        Route("GET", "/proposals/{proposal}", lambda c: owner.proposal(c.ids[0])),
        Route(
            "POST", "/proposals/{proposal}/approve",
            lambda c: owner.approve_proposal(c.ids[0], c.body), withdraws=True,
        ),
        Route(
            "POST", "/proposals/{proposal}/reject",
            lambda c: owner.reject_proposal(c.ids[0], c.body),
        ),
        Route(
            "DELETE", "/proposals/{proposal}", lambda c: owner.delete_proposal(c.ids[0]),
            status=204,
        ),
        Route(
            "GET", "/memories", lambda c: owner.memories(c.query),
            paged | {"q", "status", "scope", "kind"},
        ),
        Route("POST", "/memories", lambda c: owner.add_memory(c.body), status=201),
        Route(
            "GET", "/memories/{memory}", lambda c: owner.memory(c.ids[0], _version(c)),
            frozenset({"version"}),
        ),
        Route(
            "PATCH", "/memories/{memory}", lambda c: owner.edit_memory(c.ids[0], c.body),
            withdraws=True,
        ),
        Route(
            "DELETE", "/memories/{memory}", lambda c: owner.delete_memory(c.ids[0]), status=204,
            withdraws=True,
        ),
        Route(
            "GET", "/memories/{memory}/versions", lambda c: owner.versions(c.ids[0], c.query),
            paged,
        ),
        Route(
            "POST", "/memories/{memory}/confirm",
            lambda c: owner.assert_memory(c.ids[0], c.body, "user_confirmed"),
        ),
        Route(
            "POST", "/memories/{memory}/dispute",
            lambda c: owner.assert_memory(c.ids[0], c.body, "disputed"),
        ),
        Route(
            "GET", "/grants", lambda c: owner.grants(c.query),
            paged | {"effective_state", "memory_id", "agent_id"},
        ),
        Route("POST", "/grants", lambda c: owner.add_grant(c.body), status=201),
        Route("POST", "/grants/preview", lambda c: owner.preview_grant(c.body)),
        Route(
            "POST", "/grants/{grant}/revoke", lambda c: owner.revoke(c.ids[0], c.body),
            withdraws=True,
        ),
        Route("GET", "/grant-requests", lambda c: owner.requests(c.query), paged),
        Route("GET", "/grant-requests/{request}", lambda c: owner.request(c.ids[0])),
        Route(
            "POST", "/grant-requests/{request}/approve",
            lambda c: owner.approve(c.ids[0], c.body),
        ),
        Route("POST", "/grant-requests/{request}/deny", lambda c: owner.deny(c.ids[0], c.body)),
        Route(
            "GET", "/audit", lambda c: owner.audit(c.query),
            paged | {"actor", "result", "action", "memory_id", "grant_id", "proposal_id"},
        ),
        Route(
            "GET", "/ember/conversations",
            lambda c: ember.conversations(limit_of(c.query), c.query.get("cursor")),
            paged, ember=True,
        ),
        Route(
            "POST", "/ember/conversations", lambda c: _bare(c, ember.create),
            status=201, ember=True,
        ),
        Route(
            "GET", "/ember/conversations/{conversation}",
            lambda c: ember.conversation(c.ids[0], c.query.get("before")),
            frozenset({"before"}), ember=True,
        ),
        Route(
            "DELETE", "/ember/conversations/{conversation}", lambda c: ember.delete(c.ids[0]),
            status=204, ember=True,
        ),
        Route(
            "POST", "/ember/conversations/{conversation}/cancel",
            lambda c: _bare(c, lambda: ember.cancel(c.ids[0])), ember=True,
        ),
    ]  # fmt: skip


def _run_until(end: float, route: Route, call: Call) -> Json | None:
    with until(end):
        return route.run(call)


def _bare(call: Call, run: Callable[[], Json]) -> Json:
    """For requests whose body has nothing to say."""
    need(not call.body)
    return run()


class Headers:
    def __init__(self, raw: list[tuple[bytes, bytes]]) -> None:
        self._values: dict[str, list[str]] = {}
        for name, value in raw:
            self._values.setdefault(name.decode("latin-1").lower(), []).append(
                value.decode("latin-1")
            )

    def one(self, name: str) -> str | None:
        values = self._values.get(name, [])
        need(len(values) <= 1)
        return values[0] if values else None

    def cookies(self, name: str) -> list[str]:
        pairs = (part.partition("=") for line in self._values.get("cookie", [])
                 for part in line.split(";"))  # fmt: skip
        return [value.strip() for key, _, value in pairs if key.strip() == name][:4]


class Gateway:
    def __init__(
        self, owner: Owner, ember: Ember, sessions: Sessions, files: Files, port: int
    ) -> None:
        self._hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self._sessions, self._files, self._ember = sessions, files, ember
        self._routes = [(_compiled(route.pattern), route) for route in routes(owner, ember)]
        self._send_path = _compiled("/ember/conversations/{conversation}/messages")
        # Ember being slow must not keep the owner from the memories, or from revoking.
        self._core_pool = ThreadPoolExecutor(8, "core")
        self._ember_pool = ThreadPoolExecutor(8, "ember")
        # Whether they work has to be told most of all when the others are waiting.
        self._status_pool = ThreadPoolExecutor(STATUS_THREADS, "status")
        self._turn_pool = ThreadPoolExecutor(MAX_TURNS, "turn")
        self._turns = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        where = "-"
        try:
            answer = await self._answer(scope, receive)
            if isinstance(answer, Turn):
                await self._stream(answer, receive, send)
                return
        except WebError as error:
            where = error.code
            answer = Answer(error.status, error.as_dict())
        except Exception as error:  # noqa: BLE001 - details could contain stored text
            where = type(error).__name__
            answer = Answer(500, WebError("internal_error").as_dict())
        if answer.status >= 500:
            # Neither the path nor the query: both can hold what the owner searched for.
            print(f"hearth-web: {answer.status} {where}", file=sys.stderr, flush=True)
        await _reply(answer, send)

    async def _answer(self, scope: Scope, receive: Receive) -> Answer | Turn:
        headers, method, path = Headers(scope["headers"]), scope["method"], scope["path"]
        host = headers.one("host")
        if host not in self._hosts:
            raise WebError("host_rejected")
        need(path.startswith("/"))
        site, origin = headers.one("sec-fetch-site"), headers.one("origin")
        if path != "/api" and not path.startswith("/api/"):
            return self._file(method, path, site, headers.one("sec-fetch-mode"))
        if site not in (None, "same-origin") or origin not in (None, f"http://{host}"):
            raise WebError("origin_rejected")
        changes = method != "GET"
        if changes and origin is None:
            raise WebError("origin_rejected")
        body = await _read_body(method, headers, receive) if changes else {}
        query = _query(scope["query_string"])
        if not path.startswith(f"{API}/"):
            raise WebError("not_found")
        return await self._api(method, path.removeprefix(API), headers, query, body)

    def _file(self, method: str, path: str, site: str | None, mode: str | None) -> Answer:
        if method != "GET":
            raise WebError("method_not_allowed")
        # Another site may link here, but not load our files into its own page.
        if site not in (None, "same-origin", "none") and mode != "navigate":
            raise WebError("origin_rejected")
        if path not in self._files:
            raise WebError("not_found")
        kind, data = self._files[path]
        return Answer(kind=kind, data=data)

    async def _api(
        self, method: str, path: str, headers: Headers, query: dict[str, str], body: Json
    ) -> Answer | Turn:
        cookies = headers.cookies(COOKIE)
        passive = path in ("/session", "/status")  # polled, so no sign of the owner
        token = headers.one("x-hearth-csrf") or ""
        session = self._sessions.find(cookies, token, active=not passive)
        if path == "/session" and method in ("GET", "POST"):
            need(not query)
            return self._session(method, cookies, token, session, body)
        if session is None:
            raise WebError("unauthenticated")
        if path == "/session":
            if method != "DELETE":
                raise WebError("method_not_allowed")
            self._sessions.close(session)
            return Answer(204, headers=[_cookie("", "; Max-Age=0")])
        if found := self._send_path.fullmatch(path):
            if method != "POST":
                raise WebError("method_not_allowed")
            return await self._begin_turn(found.group(1), body)
        known = False
        for pattern, route in self._routes:
            match = pattern.fullmatch(path)
            if match is None:
                continue
            known = True
            if route.method == method:
                need(query.keys() <= route.query)
                call = Call(query, body, list(match.groups()))
                pool = self._ember_pool if route.ember else self._core_pool
                if path == "/status":
                    pool = self._status_pool
                end = time.monotonic() + READ_SECONDS  # waiting for a thread counts as well
                try:
                    result = await asyncio.get_running_loop().run_in_executor(
                        pool, _run_until, end, route, call
                    )
                except WebError as error:
                    if route.withdraws and error.code == "outcome_unknown":
                        self._ember_pool.submit(self._ember.recheck)  # it may have happened
                    raise
                if route.withdraws:  # it is done; this must neither delay nor fail it
                    self._ember_pool.submit(self._ember.recheck)
                return Answer(route.status, result)
        raise WebError("method_not_allowed" if known else "not_found")

    def _session(
        self, method: str, cookies: list[str], token: str, session: Session | None, body: Json
    ) -> Answer:
        headers = []
        if method == "POST":
            need(body.keys() == {"code"} and isinstance(body["code"], str))
            need(len(body["code"]) <= 100)
            cookie, token, session = self._sessions.open(body["code"], cookies)
            headers = [_cookie(cookie)]
        shown = {
            "authenticated": session is not None,
            "csrf_token": token if session else None,  # never to who has only the cookie
            "expires_at": session.expires_at if session else None,
            "dev_fixture": False,
        }
        return Answer(200, shown, headers)

    # -- streaming ---------------------------------------------------------------------

    async def _begin_turn(self, conversation_id: str, body: Json) -> Turn:
        if self._turns >= MAX_TURNS:
            raise WebError("limit_exceeded")
        loop = asyncio.get_running_loop()
        self._turns += 1
        try:
            return await loop.run_in_executor(
                self._ember_pool, self._ember.send, conversation_id, body
            )
        except BaseException:
            self._turns -= 1
            raise

    async def _stream(self, turn: Turn, receive: Receive, send: Send) -> None:
        """Pass events on as they come. A browser that leaves cancels the turn."""
        loop = asyncio.get_running_loop()
        events: asyncio.Queue[tuple[str, Json] | None] = asyncio.Queue()

        def pump() -> None:
            try:
                for event in turn:
                    loop.call_soon_threadsafe(events.put_nowait, event)
            finally:
                loop.call_soon_threadsafe(events.put_nowait, None)

        async def left() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass

        pumping = loop.run_in_executor(self._turn_pool, pump)
        leaving = asyncio.ensure_future(left())
        kind = b"text/event-stream; charset=utf-8"
        try:
            await send({
                "type": "http.response.start", "status": 200,
                "headers": [*SECURITY_HEADERS, (b"content-type", kind)],
            })  # fmt: skip
            while not leaving.done():
                waiting = asyncio.ensure_future(events.get())
                await asyncio.wait(
                    {waiting, leaving},
                    timeout=KEEP_ALIVE_SECONDS,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not waiting.done():
                    waiting.cancel()
                    chunk = ": still working\n\n"
                elif (event := waiting.result()) is None:
                    break
                else:
                    chunk = f"event: {event[0]}\ndata: {json.dumps(event[1])}\n\n"
                await send(
                    {"type": "http.response.body", "body": chunk.encode(), "more_body": True}
                )
            await send({"type": "http.response.body", "body": b""})
        finally:
            self._turns -= 1
            leaving.cancel()
            turn.hang_up()
            await asyncio.wait({pumping})


async def _reply(answer: Answer, send: Send) -> None:
    data = answer.data
    if data is None:
        data = b"" if answer.body is None else json.dumps(answer.body).encode()
    headers = [*SECURITY_HEADERS, *answer.headers]
    if answer.status != 204:
        headers += [
            (b"content-type", answer.kind.encode()),
            (b"content-length", str(len(data)).encode()),
        ]
    await send({"type": "http.response.start", "status": answer.status, "headers": headers})
    await send({"type": "http.response.body", "body": data})


def _cookie(token: str, extra: str = "") -> tuple[bytes, bytes]:
    text = f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict{extra}"
    return b"set-cookie", text.encode()


def _query(raw: bytes) -> dict[str, str]:
    try:
        pairs = parse_qsl(
            raw.decode("ascii"), keep_blank_values=False, errors="strict", max_num_fields=20
        )
    except ValueError:
        raise WebError("invalid_request") from None
    query = dict(pairs)
    need(len(query) == len(pairs))
    return query


async def _read_body(method: str, headers: Headers, receive: Receive) -> Json:
    length = headers.one("content-length") or "0"
    need(length.isascii() and length.isdigit())
    if len(length) > 9 or int(length) > MAX_BODY:
        raise WebError("body_too_large")
    data = b""
    try:
        async with asyncio.timeout(BODY_SECONDS):
            more = True
            while more:
                message = await receive()
                need(message["type"] == "http.request")
                data += message.get("body", b"")
                more = message.get("more_body", False)
                if len(data) > MAX_BODY:
                    raise WebError("body_too_large")
    except TimeoutError:
        raise WebError("invalid_request") from None
    if method == "DELETE" and not data:
        return {}
    kind = (headers.one("content-type") or "").partition(";")[0].strip().lower()
    if kind != "application/json":
        raise WebError("unsupported_media_type")
    try:
        return decode_payload(data)
    except ProtocolError:
        raise WebError("invalid_request") from None
