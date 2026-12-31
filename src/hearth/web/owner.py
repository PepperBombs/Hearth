"""The owner's requests, passed to the core and shaped for the browser.

Nothing here decides who may do what. Every rule is the core's, and what the
gateway adds (names, snippets, the shown state of a grant) is for display.
"""

from __future__ import annotations

import base64
import binascii
import json
import time
from collections.abc import Callable, Iterator, Set
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import search
from ..client import CoreClient, until, within
from ..ember import PURPOSE
from ..errors import HearthError
from ..methods import METHODS
from .errors import WebError, from_core, need
from .login import utc_text

Json = dict[str, Any]
Params = dict[str, str]

# The name under which the chat's agent is registered.
EMBER_NAME = "ember"

CONTENT = ("kind", "title", "body", "evidence", "occurred_at")
AUDIT_CHUNK = 500
AUDIT_SCAN = 5000  # rows looked at for one page before the browser has to ask again
NAMES_SECONDS = 10.0
CANNOT_APPROVE = ("recipient_not_declared", "request_outdated")

# The core gives up by itself after 15 seconds at its gate and 5 at the database, so one
# call gets a little more. A core that does not run at all is noticed after 3, or after 6
# if it stops during a call.
CALL_SECONDS = 22.0
READ_SECONDS = 25.0  # all core calls of one request, or those before its write
AFTER_WRITE_SECONDS = 10.0  # reading back what was written
STATE_SECONDS = 3.0


def cursor_text(key: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(key).encode()).decode()


def cursor_key(text: str, *types: type) -> list[Any]:
    try:
        key = json.loads(base64.b64decode(text.encode("ascii"), b"-_", validate=True))
    except (ValueError, binascii.Error, RecursionError):
        raise WebError("invalid_request") from None
    need(isinstance(key, list) and [type(part) for part in key] == list(types))
    return list(key)


def limit_of(query: Params, most: int = 100) -> int:
    text = query.get("limit", "50")
    need(text.isascii() and text.isdigit() and len(text) < 6 and 1 <= int(text) <= most)
    return int(text)


def fields_of(body: Json, required: Set[str], optional: Set[str] = frozenset()) -> Json:
    need(required <= body.keys() <= required | optional)
    return body


class Core:
    """One connection to the core, used by one request at a time."""

    def __init__(self, path: Path, credential: str, core_uid: int | None) -> None:
        self._client = CoreClient(path, "owner", credential, core_uid)
        self._mode: Json | None = None

    def call(self, method: str, **params: Any) -> Json:
        try:
            if METHODS["owner"][method].writes:
                self._client.connect()  # within what the request has left
                with until(time.monotonic() + CALL_SECONDS):  # from here on it may happen
                    return self._client.call(method, params)
            with within(CALL_SECONDS):
                return self._client.call(method, params)
        except HearthError as error:
            from_core(error)

    def rows(self, method: str, **params: Any) -> Iterator[Json]:
        """All rows of a list. Each page is a transaction of its own."""
        cursor: Json = {}
        while True:
            page = self.call(method, **params, **cursor)
            yield from page["items"]
            if page["next"] is None:
                return
            cursor = {"cursor": page["next"]}

    def status(self) -> Json:
        """Asked often, so a core that runs answers it without an audit entry."""
        down = {"state": "unavailable", "mode": None, "agents_isolated_from_each_other": None}
        if not self._client.is_alive() or self._client.waiting() > STATE_SECONDS:
            return down
        mode = self._mode
        try:
            if mode is None or not self._client.is_connected():
                with within(STATE_SECONDS):
                    told = self._client.call("core_status", {})
                names = ("mode", "agents_isolated_from_each_other")
                mode = self._mode = {name: told[name] for name in names}
            return {"state": "ok", **mode}
        except HearthError:
            return down

    def close(self) -> None:
        self._client.close()


class Owner:
    def __init__(self, core: Core) -> None:
        self.core = core
        self._names: dict[str, str] = {}
        self._names_until = 0.0
        self._scopes: dict[str, str] = {}  # a memory's scope never changes
        self._audit_end = 0

    # -- agents and names --------------------------------------------------------------

    def agents(self, query: Params) -> Json:
        rows = list(self.core.rows("agent_list"))
        self._remember_names(rows)
        items = [self._agent(row) for row in rows]
        return _page(items, query, lambda row: [row["agent_id"]], reverse=False)

    @staticmethod
    def _agent(row: Json) -> Json:
        names = ("agent_id", "name", "status", "model_provider", "recipient_declared",
                 "propose_scopes", "may_request_access", "former_write_scopes")  # fmt: skip
        ember = row["name"] == EMBER_NAME
        return {
            **{name: row[name] for name in names},
            "is_ember": ember,
            "purpose": PURPOSE if ember else row["purpose"],
        }

    def _agent_now(self, agent_id: str) -> Json:
        found = (row for row in self.core.rows("agent_list") if row["agent_id"] == agent_id)
        return self._agent(next(found))

    def proposing(self, agent_id: str, body: Json) -> Json:
        fields_of(body, {"scope", "allowed"})
        self.core.call("agent_proposing", agent_id=agent_id, **body)
        return _after_write(lambda: self._agent_now(agent_id))

    def requesting(self, agent_id: str, body: Json) -> Json:
        fields_of(body, {"allowed"})
        self.core.call("agent_requesting", agent_id=agent_id, **body)
        return _after_write(lambda: self._agent_now(agent_id))

    def disable(self, agent_id: str, body: Json) -> Json:
        fields_of(body, set())
        self.core.call("agent_disable", agent_id=agent_id)
        return _after_write(lambda: self._agent_now(agent_id))

    # -- proposals ---------------------------------------------------------------------

    def proposals(self, query: Params) -> Json:
        rows = list(self.core.rows("proposal_list"))
        names = ("state", "agent_id")
        rows = [row for row in rows if all(row[k] == query[k] for k in names if k in query)]
        return _page(rows, query, lambda row: [row["created_at"], row["proposal_id"]], reverse=True)

    def proposal(self, proposal_id: str) -> Json:
        row = self.core.call("proposal_get", proposal_id=proposal_id)
        about = ("type", "memory_id", "version", "title", "status", "proposal_id", "agent_id")
        conflicts = [
            {
                **{name: item.get(name) for name in about},
                "agent_name": self._agent_name(item.get("agent_id")),
            }
            for item in row["conflicts"]
        ]
        older = [
            {**grant, "recipient_name": self._party_name(grant["recipient"])}
            for grant in row["older_grants"]
        ]
        return {**row, "conflicts": conflicts, "older_grants": older}

    def approve_proposal(self, proposal_id: str, body: Json) -> Json:
        """The core compares the digest with what it would show now, and decides once."""
        fields_of(body, {"digest", "revoke_older_grants"}, {"correction", "replaces_memory_id"})
        return self.core.call("proposal_approve", proposal_id=proposal_id, **body)

    def reject_proposal(self, proposal_id: str, body: Json) -> Json:
        fields_of(body, set())
        self.core.call("proposal_reject", proposal_id=proposal_id)
        return {"proposal_id": proposal_id, "state": "rejected"}

    def delete_proposal(self, proposal_id: str) -> None:
        self.core.call("proposal_delete", proposal_id=proposal_id)

    def _remember_names(self, rows: list[Json]) -> None:
        self._names = {row["agent_id"]: row["name"] for row in rows}
        self._names_until = time.monotonic() + NAMES_SECONDS

    def _agent_name(self, agent_id: str | None) -> str | None:
        if agent_id is None:
            return None
        if time.monotonic() >= self._names_until:
            self._remember_names(list(self.core.rows("agent_list")))
        return self._names.get(agent_id)

    def _party_name(self, party: str | None) -> str | None:
        if party is None:
            return None
        if party.startswith("agent:"):
            return self._agent_name(party.removeprefix("agent:"))
        return party.removeprefix("provider:")

    # -- memories ----------------------------------------------------------------------

    def _memory(self, row: Json) -> Json:
        kind, _, author = row["author"].partition(":")
        same = ("memory_id", "version", "current_version", "scope", *CONTENT, "superseded_by",
                "created_at")  # fmt: skip
        return {
            **{name: row[name] for name in same},
            "author": {
                "kind": kind,
                "id": author,
                "name": self._agent_name(author) if kind == "agent" else None,
            },
            "status": row["asserted_status"],
            "origin": row.get("origin"),
        }

    def memories(self, query: Params) -> Json:
        limit = limit_of(query)
        wanted: Params = {k: query[k] for k in ("scope", "kind") if k in query}
        if "status" in query:
            wanted["asserted_status"] = query["status"]
        params: Json = {"query": query["q"]} if "q" in query else {}
        if "cursor" in query:
            params["cursor"] = cursor_key(query["cursor"], str, str)
        terms = search.query_terms(query.get("q", ""))
        items: list[Json] = []
        while True:
            page = self.core.call("memory_search", **params)
            for row in page["items"]:
                if any(row[name] != value for name, value in wanted.items()):
                    continue
                if len(items) == limit:
                    last = items[-1]
                    key = [last["created_at"], last["memory_id"]]
                    return {"items": items, "next_cursor": cursor_text(key)}
                shown = self._memory(row)
                for name in ("body", "evidence", "occurred_at", "origin"):
                    del shown[name]
                items.append({**shown, "snippet": search.snippet(terms, row["body"])})
            if page["next"] is None:
                return {"items": items, "next_cursor": None}
            params["cursor"] = page["next"]

    def scopes(self, query: Params) -> Json:
        counts: dict[str, int] = {}
        for row in self.core.rows("memory_search"):
            counts[row["scope"]] = counts.get(row["scope"], 0) + 1
        rows = [{"scope": scope, "count": count} for scope, count in counts.items()]
        return _page(rows, query, lambda row: [row["scope"]], reverse=False)

    def memory(self, memory_id: str, version: int | None = None) -> Json:
        params = {} if version is None else {"version": version}
        return self._memory(self.core.call("memory_get", memory_id=memory_id, **params))

    def versions(self, memory_id: str, query: Params) -> Json:
        rows = [self._memory(row) for row in self.core.rows("memory_history", memory_id=memory_id)]
        return _page(rows, query, lambda row: [row["version"]], reverse=False, types=(int,))

    def scope_of(self, memory_id: str) -> str | None:
        """For showing a source. A failure only leaves the scope out."""
        if memory_id not in self._scopes:
            try:
                scope = self.core.call("memory_get", memory_id=memory_id)["scope"]
            except WebError:
                return None
            if len(self._scopes) >= 1000:
                self._scopes.clear()
            self._scopes[memory_id] = scope
        return self._scopes[memory_id]

    def add_memory(self, body: Json) -> Json:
        fields_of(body, {"scope", "kind", "title", "body"}, {"evidence", "occurred_at"})
        given = {name: value for name, value in body.items() if value is not None}
        made = self.core.call("memory_add", **given)
        return _after_write(lambda: self.memory(made["memory_id"], made["version"]))

    def edit_memory(self, memory_id: str, body: Json) -> Json:
        """Fields that are not given keep what the expected version says."""
        fields_of(body, {"expected_version"}, set(CONTENT))
        need(len(body) > 1)
        current = self.core.call("memory_get", memory_id=memory_id)
        merged = {name: body.get(name, current[name]) for name in CONTENT}
        # If that version is no longer current, the core refuses and audits it.
        made = self.core.call(
            "memory_update",
            memory_id=memory_id,
            expected_version=body["expected_version"],
            **{name: value for name, value in merged.items() if value is not None},
        )
        return _after_write(lambda: self.memory(memory_id, made["version"]))

    def assert_memory(self, memory_id: str, body: Json, status: str) -> Json:
        version = fields_of(body, {"version"})["version"]
        self.core.call("memory_assert", memory_id=memory_id, version=version, status=status)
        return _after_write(lambda: self.memory(memory_id, version))

    def delete_memory(self, memory_id: str) -> None:
        self.core.call("memory_delete", memory_id=memory_id)
        self._scopes.pop(memory_id, None)

    # -- grants ------------------------------------------------------------------------

    def _grant(self, row: Json, titles: dict[str, str], now: str) -> Json:
        state = row["state"]
        expired = state == "active" and row["expires_at"] <= now
        return {
            **row,
            "agent_name": self._agent_name(row["agent_id"]),
            "recipient_name": self._party_name(row["recipient"]),
            "memory_title": titles.get(row["memory_id"]),
            "effective_state": "expired" if expired else state,
        }

    def _titles(self) -> dict[str, str]:
        return {row["memory_id"]: row["title"] for row in self.core.rows("memory_search")}

    def grants(self, query: Params) -> Json:
        now, titles = utc_text(datetime.now(UTC)), self._titles()
        rows = [self._grant(row, titles, now) for row in self.core.rows("grant_list")]
        names = ("effective_state", "memory_id", "agent_id")
        rows = [row for row in rows if all(row[k] == query[k] for k in names if k in query)]
        return _page(rows, query, lambda row: [row["created_at"], row["grant_id"]], reverse=True)

    def revoke(self, grant_id: str, body: Json) -> Json:
        fields_of(body, set())
        self.core.call("grant_revoke", grant_id=grant_id)

        def after() -> Json:
            now, titles = utc_text(datetime.now(UTC)), self._titles()
            found = (row for row in self.core.rows("grant_list") if row["grant_id"] == grant_id)
            return self._grant(next(found), titles, now)

        return _after_write(after)

    def _preview(self, shown: Json) -> Json:
        chain = [
            {**party, "recipient_name": self._party_name(party["recipient"])}
            for party in shown["recipient_chain"]
        ]
        return {**shown, "recipient_chain": chain}

    def preview_grant(self, body: Json) -> Json:
        terms = {"agent_id", "memory_id", "version", "fields", "purpose", "action",
                 "duration_seconds"}  # fmt: skip
        fields_of(body, terms, {"recipient"})
        # Without a recipient the core assumes the agent itself, also for a disclosure.
        need((body["action"] == "disclose") == ("recipient" in body))
        return self._preview(self.core.call("grant_preview", **body))

    def _approve(self, body: Json, request_id: str | None) -> Json:
        """The core compares the digest with what it would show now."""
        proposal = fields_of(body, {"proposal", "digest"})["proposal"]
        need(isinstance(proposal, dict) and proposal.get("access_request_id") == request_id)
        made = self.core.call("grant_approve", proposal=proposal, digest=body["digest"])
        return {"grant_id": made["grant_id"], "state": "active"}

    def add_grant(self, body: Json) -> Json:
        return self._approve(body, None)

    # -- access requests ---------------------------------------------------------------

    def _request(self, row: Json) -> Json:
        names = ("access_request_id", "agent_id", "agent_name", "memory_id", "version", "fields",
                 "purpose", "action", "recipient", "duration_seconds", "state",
                 "created_at", "cannot_approve")  # fmt: skip
        return {
            **{name: row[name] for name in names},
            "recipient_name": self._party_name(row["recipient"]),
        }

    def requests(self, query: Params) -> Json:
        rows = [self._request(row) for row in self.core.rows("request_list")]
        return _page(
            rows, query, lambda row: [row["created_at"], row["access_request_id"]], reverse=False
        )

    def request(self, request_id: str) -> Json:
        for row in self.core.rows("request_list"):
            if row["access_request_id"] == request_id:
                break
        else:
            raise WebError("not_found")
        preview: Json | None = None
        try:
            shown = self.core.call("request_preview", access_request_id=request_id)
            preview = self._preview(shown)
        except WebError as error:
            if error.code not in ("not_found", "invalid_request", *CANNOT_APPROVE):
                raise
        return {**self._request(row), "preview": preview}

    def approve(self, request_id: str, body: Json) -> Json:
        return self._approve(body, request_id)

    def deny(self, request_id: str, body: Json) -> Json:
        fields_of(body, set())
        self.core.call("request_deny", access_request_id=request_id)
        return {"access_request_id": request_id, "state": "denied"}

    # -- audit -------------------------------------------------------------------------

    def audit(self, query: Params) -> Json:
        """Newest first, although the core only reads forward from a number."""
        limit = limit_of(query, 200)
        names = {"actor": "actor_kind", "result": "result", "action": "action",
                 "memory_id": "memory_id", "grant_id": "grant_id",
                 "proposal_id": "proposal_id"}  # fmt: skip
        wanted = {names[k]: value for k, value in query.items() if k in names}
        if "cursor" in query:
            upper = int(cursor_key(query["cursor"], int)[0])
            need(0 <= upper < 2**53)
        else:
            upper = self._find_audit_end()
        items: list[Json] = []
        lowest = max(0, upper - AUDIT_SCAN)
        while upper > lowest and len(items) < limit:
            after = max(lowest, upper - AUDIT_CHUNK)
            rows = self.core.call("audit_read", after=after, limit=upper - after)["items"]
            for row in reversed([row for row in rows if row["seq"] <= upper]):
                if all(row[name] == value for name, value in wanted.items()):
                    items.append(self._event(row))
                    if len(items) == limit:
                        after = row["seq"] - 1
                        break
            upper = after
        return {"items": items, "next_cursor": cursor_text([upper]) if upper else None}

    def _find_audit_end(self) -> int:
        while True:
            page = self.core.call("audit_read", after=self._audit_end, limit=1000)
            if page["items"]:
                self._audit_end = page["items"][-1]["seq"]
            if page["next"] is None:
                return self._audit_end

    def _event(self, row: Json) -> Json:
        names = ("seq", "occurred_at", "request_id", "actor_kind", "actor_id", "action",
                 "memory_id", "version", "grant_id", "purpose", "recipient", "result", "reason",
                 "claimed_actor_id", "proposal_id")  # fmt: skip
        agent = row["actor_id"] if row["actor_kind"] == "agent" else None
        return {
            **{name: row[name] for name in names},
            "actor_name": self._agent_name(agent),
            "recipient_name": self._party_name(row["recipient"]),
        }


def _page(
    rows: list[Json],
    query: Params,
    key: Callable[[Json], list[Any]],
    *,
    reverse: bool,
    types: tuple[type, ...] | None = None,
) -> Json:
    """Sort by ``key`` and return the rows after the cursor, which is such a key."""
    limit = limit_of(query)
    rows = sorted(rows, key=key, reverse=reverse)
    if "cursor" in query:
        size = len(key(rows[0])) if rows else 0
        last = cursor_key(query["cursor"], *(types or (str,) * (size or 1))) if rows else []
        rows = [row for row in rows if (key(row) < last if reverse else key(row) > last)]
    more = len(rows) > limit
    rows = rows[:limit]
    return {"items": rows, "next_cursor": cursor_text(key(rows[-1])) if more else None}


def _after_write(read: Callable[[], Json]) -> Json:
    """The change is made. Failing to read it back must not look like a refusal."""
    try:
        with until(time.monotonic() + AFTER_WRITE_SECONDS):
            return read()
    except (WebError, StopIteration):
        raise WebError("outcome_unknown") from None
