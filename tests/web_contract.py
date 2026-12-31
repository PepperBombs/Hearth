"""docs/WEB_API.md as strict schemas, and a small browser-like client.

The same schemas judge the real gateway and the development fixture, so the two
cannot drift apart unnoticed. Unknown fields fail on purpose.
"""

from __future__ import annotations

import http.client
import json
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft202012Validator

Schema = dict[str, Any]
STATUSES = ["agent_claim", "inference", "user_confirmed", "disputed", "unverified_import"]
KINDS = [
    "event", "fact", "preference", "decision", "relation", "project_context", "goal", "working",
]  # fmt: skip
TIME: Schema = {
    "type": "string",
    "pattern": r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$",
}
TEXT: Schema = {"type": "string"}
COUNT: Schema = {"type": "integer", "minimum": 0}
VERSION: Schema = {"type": "integer", "minimum": 1}
YES_NO: Schema = {"type": "boolean"}


def an_id(prefix: str) -> Schema:
    return {"type": "string", "pattern": f"^{prefix}_[0-9a-f]{{32}}$"}


def one_of(*values: object) -> Schema:
    return {"enum": list(values)}


def maybe(schema: Schema) -> Schema:
    return {"anyOf": [schema, {"type": "null"}]}


def obj(**properties: Schema) -> Schema:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def array(item: Schema) -> Schema:
    return {"type": "array", "items": item}


def page(item: Schema) -> Schema:
    return obj(items=array(item), next_cursor=maybe(TEXT))


ERROR = obj(error=obj(code=TEXT, message=TEXT))
SESSION = obj(
    authenticated=YES_NO, csrf_token=maybe(TEXT), expires_at=maybe(TIME), dev_fixture=YES_NO
)
STATUS = obj(
    dev_fixture=YES_NO,
    core=obj(
        state=one_of("ok", "unavailable"),
        mode=one_of("separated", "single-user", None),
        agents_isolated_from_each_other=maybe(YES_NO),
    ),
    ember=obj(state=one_of("ok", "unavailable")),
    model=obj(state=one_of("ok", "loading", "missing", "unavailable", "unknown"), name=maybe(TEXT)),
)
_COMMON: dict[str, Schema] = {
    "memory_id": an_id("mem"),
    "version": VERSION,
    "current_version": VERSION,
    "scope": TEXT,
    "kind": one_of(*KINDS),
    "title": TEXT,
    "author": obj(kind=one_of("owner", "agent", "import"), id=TEXT, name=maybe(TEXT)),
    "status": one_of(*STATUSES),
    "superseded_by": maybe(VERSION),
    "created_at": TIME,
}
ORIGIN = obj(proposal_id=an_id("prp"), agent_id=an_id("agt"), agent_name=TEXT, corrected=YES_NO)
MEMORY = obj(
    **_COMMON, body=TEXT, evidence=maybe(TEXT), occurred_at=maybe(TEXT), origin=maybe(ORIGIN)
)
MEMORIES = page(obj(**_COMMON, snippet=TEXT))
VERSIONS = page(MEMORY)
SCOPES = page(obj(scope=TEXT, count=COUNT))
AGENT = obj(
    agent_id=an_id("agt"),
    name=TEXT,
    status=one_of("active", "disabled"),
    model_provider=TEXT,
    recipient_declared=YES_NO,
    is_ember=YES_NO,
    purpose=maybe(TEXT),
    propose_scopes=array(TEXT),
    may_request_access=YES_NO,
    former_write_scopes=array(TEXT),
)
AGENTS = page(AGENT)
CONFLICTS = ["newer_version", "other_proposal", "same_title"]
_PROPOSED: dict[str, Schema] = {
    "proposal_id": an_id("prp"),
    "agent_id": an_id("agt"),
    "agent_name": TEXT,
    "scope": TEXT,
    "target_memory_id": maybe(an_id("mem")),
    "base_version": maybe(VERSION),
    "kind": one_of(*KINDS),
    "title": TEXT,
    "occurred_at": maybe(TEXT),
    "created_at": TIME,
    "state": one_of("pending", "approved", "corrected", "rejected"),
    "decided_at": maybe(TIME),
    "result_memory_id": maybe(an_id("mem")),
    "result_version": maybe(VERSION),
}
PROPOSALS = page(obj(**_PROPOSED, conflicts=array(one_of(*CONFLICTS))))
PROPOSAL = obj(
    **_PROPOSED,
    body=TEXT,
    evidence=maybe(TEXT),
    conflicts=array(
        obj(
            type=one_of(*CONFLICTS),
            memory_id=maybe(an_id("mem")),
            version=maybe(VERSION),
            title=TEXT,
            status=maybe(one_of(*STATUSES)),
            proposal_id=maybe(an_id("prp")),
            agent_id=maybe(an_id("agt")),
            agent_name=maybe(TEXT),
        )
    ),
    current=maybe(
        obj(
            memory_id=an_id("mem"),
            version=VERSION,
            kind=one_of(*KINDS),
            title=TEXT,
            body=TEXT,
            evidence=maybe(TEXT),
            occurred_at=maybe(TEXT),
            status=one_of(*STATUSES),
        )
    ),
    older_grants=array(
        obj(
            grant_id=an_id("grt"),
            memory_id=an_id("mem"),
            version=VERSION,
            agent_id=an_id("agt"),
            agent_name=TEXT,
            action=one_of("read", "disclose"),
            recipient=TEXT,
            recipient_name=maybe(TEXT),
            purpose=TEXT,
            expires_at=TIME,
            gives_access=YES_NO,
        )
    ),
    digest=TEXT,
)
SAVED = obj(
    proposal_id=an_id("prp"),
    state=one_of("approved", "corrected"),
    memory_id=an_id("mem"),
    version=VERSION,
    revoked_grants=array(an_id("grt")),
)
REJECTED = obj(proposal_id=an_id("prp"), state=one_of("rejected"))
STILL_NEEDED = array(one_of("declare_recipient", "approve_again", "read", "disclose"))
_BINDING: dict[str, Schema] = {
    "agent_id": an_id("agt"),
    "memory_id": an_id("mem"),
    "version": VERSION,
    "fields": array(TEXT),
    "purpose": TEXT,
    "action": one_of("read", "disclose"),
    "recipient": TEXT,
}
GRANT = obj(
    **_BINDING,
    grant_id=an_id("grt"),
    agent_name=maybe(TEXT),
    memory_title=maybe(TEXT),
    scope=TEXT,
    recipient_name=maybe(TEXT),
    not_before=TIME,
    expires_at=TIME,
    state=one_of("active", "revoked", "imported_inactive"),
    effective_state=one_of("active", "expired", "revoked", "imported_inactive"),
    created_at=TIME,
    approved_at=maybe(TIME),
    revoked_at=maybe(TIME),
    gives_access=YES_NO,
    still_needed=STILL_NEEDED,
    ended_by=maybe(one_of("recipient_changed", "upgrade")),
)
GRANTS = page(GRANT)
PREVIEW = obj(
    proposal=obj(
        **_BINDING, not_before=TIME, expires_at=TIME, access_request_id=maybe(an_id("acc"))
    ),
    agent_name=TEXT,
    scope=TEXT,
    current_version=VERSION,
    content={"type": "object"},
    recipient_chain=array(
        obj(
            recipient=TEXT,
            recipient_name=maybe(TEXT),
            covered_by=one_of("this_approval", "existing_grant", "not_approved"),
        )
    ),
    still_needed=array(one_of("read", "disclose")),
    digest=TEXT,
)
_REQUEST: dict[str, Schema] = {
    **_BINDING,
    "access_request_id": an_id("acc"),
    "agent_name": TEXT,
    "recipient_name": maybe(TEXT),
    "duration_seconds": VERSION,
    "state": one_of("pending"),
    "created_at": TIME,
    "cannot_approve": maybe(one_of("recipient_changed", "recipient_not_declared", "upgrade")),
}
REQUESTS = page(obj(**_REQUEST))
REQUEST = obj(**_REQUEST, preview=maybe(PREVIEW))
APPROVED = obj(grant_id=an_id("grt"), state=one_of("active"))
DENIED = obj(access_request_id=an_id("acc"), state=one_of("denied"))
AUDIT = page(
    obj(
        seq=VERSION,
        occurred_at=TIME,
        request_id=an_id("req"),
        actor_kind=one_of("owner", "agent", "unknown"),
        actor_id=maybe(TEXT),
        actor_name=maybe(TEXT),
        action=TEXT,
        memory_id=maybe(TEXT),
        version=maybe(VERSION),
        grant_id=maybe(TEXT),
        purpose=maybe(TEXT),
        recipient=maybe(TEXT),
        recipient_name=maybe(TEXT),
        result=one_of("allowed", "released", "denied"),
        reason=TEXT,
        claimed_actor_id=maybe(TEXT),
        proposal_id=maybe(TEXT),
    )
)
SOURCE = obj(
    memory_id=an_id("mem"),
    title=maybe(TEXT),
    version=VERSION,
    status=maybe(one_of(*STATUSES)),
    scope=maybe(TEXT),
)
_SPOKEN: dict[str, Schema] = {
    "message_id": an_id("msg"),
    "created_at": TIME,
    "withheld": one_of(False),
    "text": TEXT,
}
WITHHELD = obj(
    message_id=an_id("msg"),
    role=one_of("assistant"),
    created_at=TIME,
    withheld=one_of(True),
    reason=one_of("sources_withdrawn", "made_before_upgrade", "core_unavailable"),
)
ANSWER: Schema = {
    "anyOf": [
        obj(
            **_SPOKEN,
            role=one_of("assistant"),
            stop_reason=one_of("complete", "length", "cancelled", "error"),
            sources=array(SOURCE),
        ),
        WITHHELD,
    ]
}
_CONVERSATION: dict[str, Schema] = {
    "conversation_id": an_id("conv"),
    "title": TEXT,
    "created_at": TIME,
    "updated_at": TIME,
    "busy": YES_NO,
}
CONVERSATION = obj(**_CONVERSATION)
CONVERSATIONS = page(CONVERSATION)
TRANSCRIPT = obj(
    **_CONVERSATION,
    messages=array({"anyOf": [obj(**_SPOKEN, role=one_of("user")), ANSWER]}),
    before=maybe(TEXT),
)
CANCELLED = obj(cancelled=YES_NO)
EVENTS: dict[str, Schema] = {
    "status": obj(status=TEXT),
    "tool_call": obj(
        call_id=TEXT,
        tool=TEXT,
        state=one_of("started", "finished", "failed"),
        result_count={"type": "null"},  # the number of sources is told at the end
        error=maybe(TEXT),
    ),
    "sources": obj(sources=array(SOURCE)),
    "delta": obj(text=TEXT),
    "done": obj(message=ANSWER),
    "error": obj(code=TEXT, message=TEXT),
}
ERROR_CODES = {
    400: {"invalid_request", "host_rejected"},
    401: {"unauthenticated", "login_code_rejected"},
    403: {"origin_rejected", "forbidden"},
    404: {"not_found"},
    405: {"method_not_allowed"},
    409: {
        "version_conflict",
        "conflict",
        "conversation_busy",
        "already_decided",
        "recipient_not_declared",
        "request_outdated",
    },
    413: {"body_too_large"},
    415: {"unsupported_media_type"},
    429: {"limit_exceeded"},
    500: {"internal_error"},
    503: {"core_unavailable", "ember_unavailable", "model_unavailable"},
    504: {"outcome_unknown"},
}


def check(value: object, schema: Schema) -> None:
    errors = [
        f"{'/'.join(map(str, error.absolute_path))}: {error.message}"
        for error in Draft202012Validator(schema).iter_errors(value)
    ]
    assert not errors, errors


@dataclass
class Reply:
    status: int
    headers: dict[str, str]
    body: bytes
    cookies: list[str] = field(default_factory=list)

    @property
    def json(self) -> Any:
        return json.loads(self.body)

    @property
    def code(self) -> str:
        """The error code, after checking that status and code belong together."""
        check(self.json, ERROR)
        code: str = self.json["error"]["code"]
        assert code in ERROR_CODES[self.status], (self.status, code)
        return code


class Browser:
    """Sends what a same-origin page would, unless a test overrides it."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.cookie: str | None = None
        self.csrf: str | None = None

    def raw(
        self, method: str, path: str, headers: dict[str, str | None], body: bytes | None
    ) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for name, value in headers.items():
            if value is not None:
                conn.putheader(name, value)
        if body is not None and "Content-Length" not in headers:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        return conn, conn.getresponse()

    def headers(self, method: str) -> dict[str, str | None]:
        host = f"127.0.0.1:{self.port}"
        made: dict[str, str | None] = {"Host": host, "Sec-Fetch-Site": "same-origin"}
        if self.cookie:
            made["Cookie"] = self.cookie
        if method != "GET":
            made |= {"Origin": f"http://{host}", "Content-Type": "application/json"}
        if self.csrf:
            made["X-Hearth-CSRF"] = self.csrf
        return made

    def send(
        self,
        method: str,
        path: str,
        body: object = None,
        headers: dict[str, str | None] | None = None,
        raw: bytes | None = None,
    ) -> Reply:
        if raw is None and method != "GET":
            raw = json.dumps({} if body is None else body).encode()
        conn, response = self.raw(method, path, {**self.headers(method), **(headers or {})}, raw)
        try:
            return Reply(
                response.status,
                {name.lower(): value for name, value in response.getheaders()},
                response.read(),
                response.headers.get_all("Set-Cookie") or [],
            )
        finally:
            conn.close()

    def get(self, path: str, schema: Schema, **headers: str | None) -> Any:
        reply = self.send("GET", f"/api/v1{path}", headers=headers)
        assert reply.status == 200, reply.body
        check(reply.json, schema)
        return reply.json

    def do(self, method: str, path: str, body: object, schema: Schema, status: int = 200) -> Any:
        reply = self.send(method, f"/api/v1{path}", body)
        assert reply.status == status, reply.body
        check(reply.json, schema)
        return reply.json

    def refused(self, method: str, path: str, body: object = None, **headers: str | None) -> str:
        return self.send(method, f"/api/v1{path}", body, headers).code

    def login(self, code: str) -> Reply:
        reply = self.send("POST", "/api/v1/session", {"code": code})
        if reply.status == 200:
            check(reply.json, SESSION)
            self.cookie = reply.cookies[0].split(";")[0]
            self.csrf = reply.json["csrf_token"]
        return reply

    def all(self, path: str, schema: Schema) -> list[Any]:
        items: list[Any] = []
        joint, cursor = "&" if "?" in path else "?", ""
        while True:
            got = self.get(path + cursor, schema)
            items += got["items"]
            if got["next_cursor"] is None:
                return items
            cursor = f"{joint}cursor={got['next_cursor']}"

    def stream(self, conversation_id: str, text: str) -> Generator[tuple[str, Any], None, None]:
        """Checked events as they arrive. Closing the generator hangs up."""
        path = f"/api/v1/ember/conversations/{conversation_id}/messages"
        raw = json.dumps({"text": text}).encode()
        conn, response = self.raw("POST", path, self.headers("POST"), raw)
        try:
            assert response.status == 200, response.read()
            kind = response.headers["Content-Type"]
            assert kind == "text/event-stream; charset=utf-8"
            name = ""
            for line in response:
                if line.startswith(b"event: "):
                    name = line[7:].decode().strip()
                elif line.startswith(b"data: "):
                    data = json.loads(line[6:])
                    check(data, EVENTS[name])
                    yield name, data
                else:
                    assert line in (b"\n", b"\r\n") or line.startswith(b":"), line
        finally:
            response.close()
            conn.close()


def check_two_secrets(browser: Browser, issue: Callable[[], str]) -> None:
    """Cookie and token are needed together, and a second tab leaves the first one alone."""
    assert browser.refused("GET", "/scopes", **{"X-Hearth-CSRF": None}) == "unauthenticated"
    assert browser.refused("POST", "/memories", {}, **{"X-Hearth-CSRF": None}) == (
        "unauthenticated"
    )
    assert browser.refused("GET", "/scopes", Cookie=None) == "unauthenticated"
    assert browser.get("/session", SESSION)["csrf_token"] == browser.csrf  # after a reload
    bare = browser.get("/session", SESSION, **{"X-Hearth-CSRF": None})
    assert bare["authenticated"] is False and bare["csrf_token"] is None

    code = issue()  # which ends nothing
    assert browser.get("/session", SESSION)["authenticated"] is True
    tab = Browser(browser.port)
    tab.cookie = old = browser.cookie  # a browser keeps one cookie for all its tabs
    assert tab.login(code).status == 200
    browser.cookie = tab.cookie
    assert tab.cookie != old and tab.csrf != browser.csrf
    for page in (browser, tab):
        assert page.get("/session", SESSION)["csrf_token"] == page.csrf
    assert tab.refused("GET", "/scopes", Cookie=old) == "unauthenticated"
