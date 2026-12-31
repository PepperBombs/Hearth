"""DEVELOPMENT FIXTURE for the front end. Not Hearth, not a demo, no inference.

It answers the API of docs/WEB_API.md from made-up data in memory, so the front
end can be built before the backend is ready. Every response carries
``X-Hearth-Fixture: 1`` and every chat text starts with "[FAKE SERVICE]". Nothing here
is a security boundary. The demo's start command neither ships nor starts it.

Standard library only: python3.11 tools/web_fixture.py --web ./web --port 8788
"""

from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import json
import re
import secrets
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

LOGIN_CODE = "F1XT-F1XT-F1XT-F1XT-F1XT"
MARK = "[FAKE SERVICE] "
COOKIE = "hearth_fixture_session"
MAX_BODY = 512 * 1024
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".webmanifest": "application/manifest+json",
}
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self';"
    " connect-src 'self'; manifest-src 'self'; form-action 'self'; base-uri 'none';"
    " frame-ancestors 'none'; require-trusted-types-for 'script'; trusted-types 'none'"
)
HEADERS = {
    "X-Hearth-Fixture": "1",
    "Cache-Control": "no-store",
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
KINDS = (
    "event", "fact", "preference", "decision", "relation", "project_context", "goal", "working",
)  # fmt: skip
FIELDS = ("title", "body", "kind", "assertion_status", "evidence", "occurred_at", "author")
PROPOSAL = {
    "agent_id", "memory_id", "version", "fields", "purpose", "action", "recipient",
    "not_before", "expires_at", "access_request_id",
}  # fmt: skip
CONTENT = ("kind", "title", "body", "evidence", "occurred_at")
HIDDEN = ("body", "evidence", "occurred_at", "origin")  # not in the list of memories

Json = dict[str, Any]


class Problem(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


def stamp(moment: datetime | None = None) -> str:
    return (moment or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(16)}"


def fixed_id(prefix: str, number: int) -> str:
    return f"{prefix}_{number:032x}"


def need(condition: object) -> None:
    if not condition:
        raise Problem(400, "invalid_request")


EMBER, WRITER = fixed_id("agt", 1), fixed_id("agt", 2)
CLIENT_A, CLIENT_B = fixed_id("agt", 3), fixed_id("agt", 4)
OWNER = fixed_id("own", 1)
PROVIDER = "provider:fixture-model"
PURPOSE = "ember chat"
SHARED = "project handover"  # the purpose of the two outside clients


class State:
    """Everything the fixture knows. One lock guards all of it."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.lock = threading.RLock()
        self.sessions: dict[str, Json] = {}
        self.agents: dict[str, Json] = {
            EMBER: self._agent(EMBER, "ember", PROVIDER, PURPOSE),
            # From before: it has no declared recipient, and once wrote memories itself.
            WRITER: self._agent(WRITER, "agent-a", "none", None, former=["project:demo"]),
            CLIENT_A: self._agent(CLIENT_A, "editor", "provider:cloud-a", SHARED,
                                  proposes=["project:demo"]),
            CLIENT_B: self._agent(CLIENT_B, "terminal", "provider:cloud-b", SHARED,
                                  proposes=["personal", "project:demo"]),
        }  # fmt: skip
        self.proposals: dict[str, Json] = {}
        self.memories: dict[str, list[Json]] = {}
        self.grants: list[Json] = []
        self.requests: list[Json] = []
        self.audit: list[Json] = []
        self.conversations: dict[str, Json] = {}
        self.running: dict[str, threading.Event] = {}
        self._seed()

    # -- data ----------------------------------------------------------------------

    @staticmethod
    def _agent(
        agent_id: str, name: str, provider: str, purpose: str | None,
        proposes: list[str] | None = None, former: list[str] | None = None,
    ) -> Json:  # fmt: skip
        return {
            "agent_id": agent_id, "name": name, "status": "active", "model_provider": provider,
            "recipient_declared": provider.startswith("provider:"), "is_ember": name == "ember",
            "purpose": purpose, "propose_scopes": proposes or [], "may_request_access": False,
            "former_write_scopes": former or [],
        }  # fmt: skip

    def _seed_proposals(self) -> None:
        """One of each kind of conflict, one without, and decided ones."""
        rows = [
            (CLIENT_A, "project:demo", None, "decision", "Backup time",
             "Backups run every night at two."),
            (CLIENT_B, "project:demo", None, "decision", "storage plan",
             "The project moves its data to a cloud database."),
            (CLIENT_A, "project:demo", (fixed_id("mem", 2), 1), "project_context",
             "Handover scope", "The handover covers storage and backups only."),
            (CLIENT_B, "project:demo", (fixed_id("mem", 2), 2), "project_context",
             "Handover scope", "The handover covers storage, backups, documents and the budget."),
            # In Chinese: "Meeting time", "Meetings are in the morning if possible."
            (CLIENT_B, "personal", None, "preference", "\u4f1a\u8bae\u65f6\u95f4",
             "\u4f1a\u8bae\u5c3d\u91cf\u5b89\u6392\u5728\u4e0a\u5348\u3002"),
            (CLIENT_A, "project:many", (fixed_id("mem", 8), 1), "working", "Sample 8",
             "Made-up sample number 8, now with more to say."),
            (CLIENT_A, "project:demo", None, "fact", "Small talk", "The weather was nice."),
        ]  # fmt: skip
        start = datetime.now(UTC) - timedelta(hours=5)
        for number, (agent, scope, target, kind, title, body) in enumerate(rows, 1):
            about, version = target or (None, None)
            self.proposals[fixed_id("prp", number)] = {
                "proposal_id": fixed_id("prp", number), "agent_id": agent,
                "agent_name": self.agents[agent]["name"], "scope": scope,
                "target_memory_id": about, "base_version": version, "kind": kind,
                "title": title, "body": body + " (made-up sample)",
                "evidence": "Made-up sample, not a real record", "occurred_at": None,
                "created_at": stamp(start + timedelta(minutes=number)), "state": "pending",
                "decided_at": None, "result_memory_id": None, "result_version": None,
            }  # fmt: skip
        self.accept(self.proposals[fixed_id("prp", 6)], {}, None)
        self.proposals[fixed_id("prp", 7)] |= {"state": "rejected", "decided_at": stamp()}

    def conflicts(self, proposal: Json) -> list[Json]:
        if proposal["state"] != "pending":
            return []
        empty = {"memory_id": None, "version": None, "status": None, "proposal_id": None,
                 "agent_id": None, "agent_name": None}  # fmt: skip
        title, target, found = proposal["title"].casefold(), proposal["target_memory_id"], []
        for memory_id, versions in self.memories.items():
            row = versions[-1]
            newer = memory_id == target and row["version"] != proposal["base_version"]
            same = (memory_id != target and row["scope"] == proposal["scope"]
                    and row["title"].casefold() == title)  # fmt: skip
            if newer or same:
                found.append({
                    **empty, "type": "newer_version" if newer else "same_title",
                    "memory_id": memory_id, "version": row["version"], "title": row["title"],
                    "status": row["status"],
                })  # fmt: skip
        for other in self.proposals.values():
            if other is proposal or other["state"] != "pending":
                continue
            alike = other["scope"] == proposal["scope"] and other["title"].casefold() == title
            if alike or (target is not None and other["target_memory_id"] == target):
                found.append({
                    **empty, "type": "other_proposal", "title": other["title"],
                    **{name: other[name] for name in ("proposal_id", "agent_id", "agent_name")},
                })  # fmt: skip
        return found

    def review(self, proposal: Json) -> Json:
        conflicts, target = self.conflicts(proposal), proposal["target_memory_id"]
        current = None
        if target in self.memories:
            names = ("memory_id", "version", *CONTENT, "status")
            current = {name: self.memories[target][-1][name] for name in names}
        about = {item["memory_id"] for item in conflicts if item["type"] == "same_title"} | {target}
        shown_of_grant = (
            "grant_id", "memory_id", "version", "agent_id", "agent_name", "action", "recipient",
            "recipient_name", "purpose", "expires_at", "gives_access",
        )  # fmt: skip
        older = [
            {name: self.shown_grant(grant)[name] for name in shown_of_grant}
            for grant in self.grants
            if proposal["state"] == "pending" and grant["memory_id"] in about
            and self.shown_grant(grant)["effective_state"] == "active"
        ]  # fmt: skip
        shown = {**proposal, "conflicts": conflicts, "current": current, "older_grants": older}
        digest = hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()
        return {**shown, "digest": digest}

    def accept(self, proposal: Json, correction: Json, replaces: str | None) -> Json:
        content = {**{name: proposal[name] for name in CONTENT}, **correction}
        check_content(content)
        changed = any(content[name] != proposal[name] for name in CONTENT)
        memory_id = proposal["target_memory_id"] or replaces or new_id("mem")
        self.memories.setdefault(memory_id, [])
        agent = {name: proposal[name] for name in ("agent_id", "agent_name")}
        author = {"kind": "agent", "id": agent["agent_id"], "name": agent["agent_name"]}
        if changed:
            author = {"kind": "owner", "id": OWNER, "name": None}
        made = self._append(
            memory_id, {**content, "memory_id": memory_id, "scope": proposal["scope"]}, author,
            "user_confirmed",
        )  # fmt: skip
        made["origin"] = {"proposal_id": proposal["proposal_id"], **agent, "corrected": changed}
        proposal |= {
            "state": "corrected" if changed else "approved", "decided_at": stamp(),
            "result_memory_id": memory_id, "result_version": made["version"],
        }  # fmt: skip
        self.owner_log("proposal.approve", f"{proposal['state']}_by_owner", memory_id=memory_id,
                       version=made["version"], proposal_id=proposal["proposal_id"])  # fmt: skip
        return made

    def proposal(self, proposal_id: str) -> Json:
        if proposal_id not in self.proposals:
            raise Problem(404, "not_found")
        return self.proposals[proposal_id]

    def _seed(self) -> None:
        start = datetime.now(UTC) - timedelta(days=3)
        rows = [
            ("project:demo", "decision", "Storage plan",
             "The project keeps its data in local storage, not in a cloud database.",
             "agent_claim", WRITER),
            ("project:demo", "project_context", "Handover scope",
             "The handover covers storage, backups and documents.", "user_confirmed", None),
            ("project:demo", "inference", "Launch date",
             "Judging by the progress, it may launch in February.", "inference", WRITER),
            # Chinese and mixed data, for search and display. "Drinking tea", "Only Oolong tea
            # in the afternoon, no sugar."; below "camping" and "by the lake".
            ("personal", "preference", "\u559d\u8336",
             "\u4e0b\u5348\u53ea\u559d Oolong \u4e4c\u9f99\u8336\uff0c\u4e0d\u52a0\u7cd6\u3002",
             "user_confirmed", None),
            ("personal", "fact", "Library books",
             "The library books are due back by January 12.", "disputed", WRITER),
            ("import:notes", "event", "Old note: camping \u9732\u8425",
             "Camped by the lake \u6e56\u8fb9 last September and forgot the lamp.",
             "unverified_import", "import"),
        ]  # fmt: skip
        for number, (scope, kind, title, body, status, author) in enumerate(rows, 1):
            if author is None:
                who = {"kind": "owner", "id": OWNER, "name": None}
            elif author == "import":
                who = {"kind": "import", "id": "notes", "name": None}
            else:
                who = {"kind": "agent", "id": author, "name": "agent-a"}
            self.memories[fixed_id("mem", number)] = [{
                "memory_id": fixed_id("mem", number), "version": 1, "current_version": 1,
                "scope": scope, "kind": kind if kind in KINDS else "goal", "title": title,
                "body": body + " (made-up sample)", "evidence": "Made-up sample, not a real record",
                "occurred_at": "2026-12-28T10:00:00+08:00", "author": who, "status": status,
                "superseded_by": None, "created_at": stamp(start + timedelta(hours=number)),
                "origin": None,
            }]  # fmt: skip
        old = self.memories[fixed_id("mem", 2)][0]
        self._append(fixed_id("mem", 2), {
            **old, "body": "The handover covers storage, backups, documents and the on-call list.",
        }, {"kind": "agent", "id": WRITER, "name": "agent-a"}, "agent_claim")  # fmt: skip
        for number in range(7, 65):  # enough rows to need a second page
            self.memories[fixed_id("mem", number)] = [{
                **copy.deepcopy(old), "memory_id": fixed_id("mem", number), "scope": "project:many",
                "kind": "working", "title": f"Sample {number}",
                "body": f"Made-up sample number {number}.",
                "current_version": 1, "superseded_by": None,
                "created_at": stamp(start + timedelta(minutes=number)),
            }]  # fmt: skip
        self._seed_proposals()
        now = datetime.now(UTC)
        first = fixed_id("mem", 1)
        self._grant(first, "read", f"agent:{EMBER}", now, now + timedelta(days=1), "active")
        self._grant(first, "disclose", PROVIDER, now, now + timedelta(days=1), "active")
        # Approved before the upgrade as well, so a proposal shows one that gives nothing now.
        self._grant(first, "read", f"agent:{EMBER}", start, now + timedelta(days=5),
                    "active")["ended_by"] = "upgrade"  # fmt: skip
        self._grant(fixed_id("mem", 4), "read", f"agent:{EMBER}", start, now - timedelta(hours=1),
                    "active")  # fmt: skip
        self._grant(fixed_id("mem", 6), "read", f"agent:{WRITER}", start, now + timedelta(days=9),
                    "imported_inactive")  # fmt: skip
        self._grant(fixed_id("mem", 5), "read", f"agent:{WRITER}", start, now + timedelta(days=9),
                    "revoked")  # fmt: skip
        for action, recipient in (("read", f"agent:{EMBER}"), ("disclose", PROVIDER)):
            old = self._grant(fixed_id("mem", 3), action, recipient, start,
                              now + timedelta(days=5), "active")  # fmt: skip
            old["ended_by"] = "upgrade"
        for memory, action, recipient in (
            (fixed_id("mem", 2), "read", f"agent:{EMBER}"),
            (fixed_id("mem", 2), "disclose", PROVIDER),
            (fixed_id("mem", 999), "read", f"agent:{EMBER}"),  # does not exist: deny only
        ):
            self.request(memory, action, recipient)
        self.request(fixed_id("mem", 3), "read", f"agent:{EMBER}")
        self.requests[-1]["cannot_approve"] = "upgrade"
        self._seed_kept_answer()
        conversation = self._conversation()
        conversation["title"] = "Is the storage plan settled?"
        source = self._source(first)
        conversation["messages"] = [
            self._message("user", "Is the storage plan settled?"),
            self._message("assistant", f"{MARK}This is a fixed example, not the answer of a model.",
                          sources=[source]),
            self._message("user", "And what about the on-call list?"),
            self._withheld("sources_withdrawn"),
        ]  # fmt: skip
        self.log("agent", EMBER, "memory.read.deliver", "released", "grant_valid", memory_id=first,
                 version=1, grant_id=self.grants[0]["grant_id"], purpose="ember chat",
                 recipient=f"agent:{EMBER}")  # fmt: skip
        self.log("agent", EMBER, "memory.read.prepare", "denied", "no_read_grant",
                 memory_id=fixed_id("mem", 4), version=1, purpose="ember chat")  # fmt: skip
        self.log("unknown", None, "session.start", "denied", "agent_uid_mismatch", claimed=WRITER)

    def _seed_kept_answer(self) -> None:
        """An old chat after an upgrade: its answer cannot be checked and stays hidden."""
        old = self._conversation()
        old["title"] = "When do we launch?"
        old["messages"] = [
            self._message("user", "When do we launch?"), self._withheld("made_before_upgrade"),
        ]  # fmt: skip

    def _withheld(self, reason: str) -> Json:
        made = self._message("assistant", "")
        kept = {name: made[name] for name in ("message_id", "role", "created_at")}
        return {**kept, "withheld": True, "reason": reason}

    def _append(self, memory_id: str, content: Json, author: Json, status: str) -> Json:
        versions = self.memories[memory_id]
        number = len(versions) + 1
        for row in versions:
            row["current_version"] = number
            keep = row["status"] == "user_confirmed" and status != "user_confirmed"
            if row["superseded_by"] is None and not keep:
                row["superseded_by"] = number
        added = {
            **{name: content[name] for name in (*CONTENT, "memory_id", "scope")},
            "version": number, "current_version": number, "author": author, "status": status,
            "superseded_by": None, "created_at": stamp(), "origin": None,
        }  # fmt: skip
        versions.append(added)
        return added

    def _grant(
        self, memory_id: str, action: str, recipient: str, begin: datetime, end: datetime,
        state: str, fields: list[str] | None = None, version: int = 1, agent: str | None = None,
    ) -> Json:  # fmt: skip
        agent = agent or (recipient[6:] if recipient.startswith("agent:") else EMBER)
        found = self.memories[memory_id][0]
        grant = {
            "grant_id": new_id("grt"), "agent_id": agent,
            "agent_name": self.agents[agent]["name"], "memory_id": memory_id, "version": version,
            "scope": found["scope"], "fields": fields or ["title", "body"],
            "purpose": self.agents[agent]["purpose"] or PURPOSE,
            "action": action, "recipient": recipient,
            "recipient_name": self.name_of(recipient), "not_before": stamp(begin),
            "expires_at": stamp(end), "state": state, "created_at": stamp(begin),
            "approved_at": None if state == "imported_inactive" else stamp(begin),
            "revoked_at": stamp() if state == "revoked" else None, "ended_by": None,
        }  # fmt: skip
        self.grants.append(grant)
        return grant

    def _conversation(self) -> Json:
        now = stamp()
        made: Json = {"conversation_id": new_id("conv"), "title": "", "created_at": now,
                "updated_at": now, "messages": []}  # fmt: skip
        self.conversations[made["conversation_id"]] = made
        return made

    @staticmethod
    def _message(role: str, text: str, sources: list[Json] | None = None) -> Json:
        made: Json = {"message_id": new_id("msg"), "role": role, "created_at": stamp(),
                      "withheld": False, "text": text}  # fmt: skip
        if role == "assistant":
            made |= {"stop_reason": "complete", "sources": sources or []}
        return made

    def _source(self, memory_id: str) -> Json:
        row = self.memories[memory_id][0]
        return {name: row[name] for name in ("memory_id", "title", "version", "status", "scope")}

    def name_of(self, party: str | None) -> str | None:
        if party is None:
            return None
        if party.startswith("agent:"):
            agent = self.agents.get(party[6:])
            return str(agent["name"]) if agent else None
        return party.removeprefix("provider:")

    def log(
        self, kind: str, who: str | None, action: str, result: str, reason: str,
        claimed: str | None = None, **ids: Any,
    ) -> None:  # fmt: skip
        self.audit.append({
            "seq": len(self.audit) + 1, "occurred_at": stamp(), "request_id": new_id("req"),
            "actor_kind": kind, "actor_id": who,
            "actor_name": self.name_of(f"agent:{who}"),
            "action": action, "memory_id": None, "version": None, "grant_id": None,
            "purpose": None, "recipient": None, "proposal_id": None, **ids,
            "recipient_name": self.name_of(ids.get("recipient")), "result": result,
            "reason": reason, "claimed_actor_id": claimed,
        })  # fmt: skip

    def owner_log(self, action: str, reason: str = "owner_access", **ids: Any) -> None:
        self.log("owner", OWNER, action, "allowed", reason, **ids)

    # -- requests ------------------------------------------------------------------

    def versions(self, memory_id: str) -> list[Json]:
        need(re.fullmatch(r"mem_[0-9a-f]{32}", memory_id))
        if memory_id not in self.memories:
            raise Problem(404, "not_found")
        return self.memories[memory_id]

    def version(self, memory_id: str, number: object) -> Json:
        versions = self.versions(memory_id)
        need(type(number) is int and number >= 1)
        assert isinstance(number, int)
        if number > len(versions):
            raise Problem(404, "not_found")
        return versions[number - 1]

    def shown_grant(self, grant: Json) -> Json:
        effective = grant["state"]
        if effective == "active" and grant["expires_at"] <= stamp():
            effective = "expired"
        versions = self.memories.get(grant["memory_id"])
        title = versions[-1]["title"] if versions else None
        needed: list[str] = []
        agent = self.agents[grant["agent_id"]]
        live = effective == "active" and agent["status"] == "active"
        if live and not agent["recipient_declared"]:
            needed = ["declare_recipient", "approve_again"]
        elif live and grant["ended_by"]:
            needed = ["approve_again"]
        elif live:
            needed = self.still_needed(grant)
        return {
            **grant, "effective_state": effective, "memory_title": title,
            "ended_by": grant["ended_by"] if grant["state"] == "active" else None,
            "gives_access": live and not needed, "still_needed": needed,
        }  # fmt: skip

    def still_needed(self, terms: Json) -> list[str]:
        """Which other approval the agent needs for the same fields. Simpler than the core's."""
        agent = self.agents[terms["agent_id"]]
        wanted = {("read", f"agent:{terms['agent_id']}"), ("disclose", agent["model_provider"])}
        wanted.discard((terms["action"], terms["recipient"]))
        same, now = ("agent_id", "memory_id", "version", "purpose"), stamp()
        return sorted(
            {
                action
                for action, recipient in wanted
                if not any(
                    (grant["action"], grant["recipient"]) == (action, recipient)
                    and all(grant[name] == terms[name] for name in same)
                    and set(terms["fields"]) <= set(grant["fields"])
                    and grant["state"] == "active" and grant["expires_at"] > now
                    and not grant["ended_by"]
                    for grant in self.grants
                )
            },
            reverse=True,
        )  # fmt: skip

    def preview(self, request: Json) -> Json | None:
        versions = self.memories.get(request["memory_id"])
        if request["cannot_approve"]:
            return None
        if versions is None or request["version"] > len(versions):
            return None
        row, now = versions[request["version"] - 1], datetime.now(UTC)
        names = ("agent_id", "memory_id", "version", "fields", "purpose", "action", "recipient")
        return self._bound({
            **{name: request[name] for name in names}, "not_before": stamp(now),
            "expires_at": stamp(now + timedelta(seconds=request["duration_seconds"])),
            "access_request_id": request["access_request_id"],
        }, row, versions[-1]["version"])  # fmt: skip

    def _bound(self, proposal: Json, row: Json, current: int) -> Json:
        if not self.agents[proposal["agent_id"]]["recipient_declared"]:
            raise Problem(409, "recipient_not_declared")
        parties = [proposal["recipient"]]
        if parties[0].startswith("agent:"):
            parties.append(self.agents[parties[0][6:]]["model_provider"])
        chain = []
        for party in parties:
            covered = "this_approval" if party == proposal["recipient"] else "not_approved"
            if covered == "not_approved" and any(
                grant["recipient"] == party and grant["memory_id"] == proposal["memory_id"]
                and self.shown_grant(grant)["effective_state"] == "active"
                for grant in self.grants
            ):  # fmt: skip
                covered = "existing_grant"
            chain.append(
                {"recipient": party, "recipient_name": self.name_of(party), "covered_by": covered}
            )
        author = f"{row['author']['kind']}:{row['author']['id']}"
        view = {**row, "assertion_status": row["status"], "author": author}
        shown = {
            "proposal": proposal, "agent_name": self.agents[proposal["agent_id"]]["name"],
            "scope": row["scope"], "current_version": current,
            "content": {name: view.get(name) for name in proposal["fields"]},
            "recipient_chain": chain, "still_needed": self.still_needed(proposal),
        }  # fmt: skip
        digest = hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()
        return {**shown, "digest": digest}

    def grant_from(self, proposal: Json) -> Json:
        begin, end = (
            datetime.fromisoformat(proposal[name]) for name in ("not_before", "expires_at")
        )
        made = self._grant(proposal["memory_id"], proposal["action"], proposal["recipient"], begin,
                           end, "active", proposal["fields"], proposal["version"],
                           proposal["agent_id"])  # fmt: skip
        self.owner_log("grant.approve", "approved_by_owner", grant_id=made["grant_id"],
                       memory_id=made["memory_id"], version=made["version"])  # fmt: skip
        return made

    def request(self, memory_id: str, action: str, recipient: str) -> None:
        self.requests.append({
            "access_request_id": new_id("acc"), "agent_id": EMBER, "agent_name": "ember",
            "memory_id": memory_id, "version": 1, "fields": ["title", "body", "assertion_status"],
            "purpose": PURPOSE, "action": action, "recipient": recipient,
            "recipient_name": self.name_of(recipient), "duration_seconds": 86400,
            "state": "pending", "created_at": stamp(), "cannot_approve": None,
        })  # fmt: skip

    def pending(self, request_id: str) -> Json:
        for request in self.requests:
            if request["access_request_id"] == request_id:
                return request
        raise Problem(404, "not_found")


def page(rows: list[Json], query: dict[str, str], most: int = 100) -> Json:
    try:
        limit = int(query.get("limit", "50"))
        start = int(base64.urlsafe_b64decode(query["cursor"])) if "cursor" in query else 0
    except ValueError:
        raise Problem(400, "invalid_request") from None
    need(1 <= limit <= most and start >= 0)
    more = base64.urlsafe_b64encode(str(start + limit).encode()).decode()
    return {
        "items": rows[start : start + limit],
        "next_cursor": more if len(rows) > start + limit else None,
    }


def chosen(rows: list[Json], query: dict[str, str], names: dict[str, str]) -> list[Json]:
    return [row for row in rows if all(row[names[k]] == v for k, v in query.items() if k in names)]


# -- handlers: (state, query, body, *path parts) -> (status, body) --------------------

Answer = tuple[int, Any]


def get_status(state: State, query: Json, body: Json) -> Answer:
    args = state.args
    core, ember = args.core == "ok", args.ember == "ok"
    return 200, {
        "dev_fixture": True,
        "core": {"state": args.core if core else "unavailable",
                 "mode": "separated" if core else None,
                 "agents_isolated_from_each_other": True if core else None},
        "ember": {"state": "ok" if ember else "unavailable"},
        "model": {"state": args.model if ember else "unknown",
                  "name": "fixture-model" if ember else None},
    }  # fmt: skip


def get_scopes(state: State, query: Json, body: Json) -> Answer:
    counts: dict[str, int] = {}
    for versions in state.memories.values():
        counts[versions[0]["scope"]] = counts.get(versions[0]["scope"], 0) + 1
    return 200, page([{"scope": k, "count": n} for k, n in sorted(counts.items())], query)


def get_agents(state: State, query: Json, body: Json) -> Answer:
    return 200, page(list(state.agents.values()), query)


def agent_of(state: State, agent_id: str) -> Json:
    if state.agents.get(agent_id, {}).get("status") != "active":
        raise Problem(404, "not_found")
    return state.agents[agent_id]


def set_proposing(state: State, query: Json, body: Json, agent_id: str) -> Answer:
    need(body.keys() == {"scope", "allowed"} and isinstance(body["allowed"], bool))
    need(isinstance(body["scope"], str) and re.fullmatch(r"[a-z0-9][a-z0-9:_/-]*", body["scope"]))
    agent = agent_of(state, agent_id)
    scopes = set(agent["propose_scopes"]) - {body["scope"]}
    agent["propose_scopes"] = sorted(scopes | ({body["scope"]} if body["allowed"] else set()))
    reason = "proposing_allowed" if body["allowed"] else "proposing_withdrawn"
    state.owner_log("agent.set_proposing", reason, recipient=f"agent:{agent_id}")
    return 200, agent


def set_requesting(state: State, query: Json, body: Json, agent_id: str) -> Answer:
    need(body.keys() == {"allowed"} and isinstance(body["allowed"], bool))
    agent = agent_of(state, agent_id)
    agent["may_request_access"] = body["allowed"]
    reason = "requesting_allowed" if body["allowed"] else "requesting_withdrawn"
    state.owner_log("agent.set_requesting", reason, recipient=f"agent:{agent_id}")
    return 200, agent


def disable_agent(state: State, query: Json, body: Json, agent_id: str) -> Answer:
    need(not body)
    agent = agent_of(state, agent_id)
    agent["status"] = "disabled"
    state.owner_log("agent.disable", "agent_disabled", recipient=f"agent:{agent_id}")
    return 200, agent


def list_proposals(state: State, query: Json, body: Json) -> Answer:
    rows = [
        {
            **{name: value for name, value in row.items() if name not in ("body", "evidence")},
            "conflicts": sorted({item["type"] for item in state.conflicts(row)}),
        }
        for row in state.proposals.values()
    ]
    rows.sort(key=lambda row: (row["created_at"], row["proposal_id"]), reverse=True)
    state.owner_log("proposal.list")
    return 200, page(chosen(rows, query, {"state": "state", "agent_id": "agent_id"}), query)


def get_proposal(state: State, query: Json, body: Json, proposal_id: str) -> Answer:
    found = state.review(state.proposal(proposal_id))
    state.owner_log("proposal.review", proposal_id=proposal_id)
    return 200, found


def approve_proposal(state: State, query: Json, body: Json, proposal_id: str) -> Answer:
    needed, optional = {"digest", "revoke_older_grants"}, {"correction", "replaces_memory_id"}
    need(needed <= body.keys() <= needed | optional)
    correction, replaces = body.get("correction", {}), body.get("replaces_memory_id")
    need(isinstance(correction, dict) and correction.keys() <= set(CONTENT))
    need("correction" not in body or correction)
    need(isinstance(body["revoke_older_grants"], bool))
    proposal = state.proposal(proposal_id)
    if proposal["state"] != "pending":
        raise Problem(409, "already_decided")
    shown = state.review(proposal)
    if shown["digest"] != body["digest"]:
        raise Problem(409, "conflict")
    if "replaces_memory_id" in body:
        offered = [i["memory_id"] for i in shown["conflicts"] if i["type"] == "same_title"]
        need(proposal["target_memory_id"] is None and replaces in offered)
    becomes = proposal["target_memory_id"] or replaces
    stopped = [g["grant_id"] for g in shown["older_grants"] if g["memory_id"] == becomes]
    need(stopped or not shown["older_grants"] or not body["revoke_older_grants"])
    stopped = stopped if body["revoke_older_grants"] else []
    made = state.accept(proposal, correction, replaces)
    for grant in state.grants:
        if grant["grant_id"] in stopped:
            grant |= {"state": "revoked", "revoked_at": stamp()}
    return 200, {
        "proposal_id": proposal_id, "state": proposal["state"], "memory_id": made["memory_id"],
        "version": made["version"], "revoked_grants": stopped,
    }  # fmt: skip


def reject_proposal(state: State, query: Json, body: Json, proposal_id: str) -> Answer:
    need(not body)
    proposal = state.proposal(proposal_id)
    if proposal["state"] != "pending":
        raise Problem(409, "already_decided")
    proposal |= {"state": "rejected", "decided_at": stamp()}
    state.owner_log("proposal.reject", "rejected_by_owner", proposal_id=proposal_id)
    return 200, {"proposal_id": proposal_id, "state": "rejected"}


def delete_proposal(state: State, query: Json, body: Json, proposal_id: str) -> Answer:
    state.proposal(proposal_id)
    del state.proposals[proposal_id]
    for versions in state.memories.values():
        for row in versions:
            if row["origin"] and row["origin"]["proposal_id"] == proposal_id:
                row["origin"] = None
    state.owner_log("proposal.delete", "deleted_by_owner", proposal_id=proposal_id)
    return 204, None


def list_memories(state: State, query: Json, body: Json) -> Answer:
    terms = query.get("q", "").casefold().split()
    rows = []
    for versions in state.memories.values():
        row = versions[-1]
        text = f"{row['title']}\n{row['body']}".casefold()
        if all(term in text for term in terms):
            shown = {k: v for k, v in row.items() if k not in HIDDEN}
            rows.append({**shown, "snippet": row["body"][:80]})
    rows.sort(key=lambda row: (row["created_at"], row["memory_id"]), reverse=True)
    state.owner_log("memory.search")
    return 200, page(
        chosen(rows, query, {"status": "status", "scope": "scope", "kind": "kind"}), query
    )


def add_memory(state: State, query: Json, body: Json) -> Answer:
    need({"scope", "kind", "title", "body"} <= body.keys() <= {"scope", *CONTENT})
    need(isinstance(body["scope"], str) and re.fullmatch(r"[a-z0-9][a-z0-9:_/-]*", body["scope"]))
    memory_id = new_id("mem")
    state.memories[memory_id] = []
    content = {"evidence": None, "occurred_at": None, **body, "memory_id": memory_id}
    try:
        check_content(content)
    except Problem:
        del state.memories[memory_id]
        raise
    made = state._append(memory_id, content, {"kind": "owner", "id": OWNER, "name": None},
                         "user_confirmed")  # fmt: skip
    state.owner_log("memory.add", "user_confirmed", memory_id=memory_id, version=1)
    return 201, made


def check_content(content: Json) -> None:
    need(content["kind"] in KINDS)
    for name, most in (("title", 200), ("body", 65536), ("evidence", 2000)):
        value = content[name]
        if not (value is None and name == "evidence"):
            need(isinstance(value, str) and value.strip() and len(value) <= most)
    if content["occurred_at"] is not None:
        try:
            need(datetime.fromisoformat(content["occurred_at"]).tzinfo)
        except (TypeError, ValueError):
            raise Problem(400, "invalid_request") from None


def get_memory(state: State, query: Json, body: Json, memory_id: str) -> Answer:
    versions = state.versions(memory_id)
    number = query.get("version", str(len(versions)))
    need(number.isdigit())
    state.owner_log("memory.read", memory_id=memory_id, version=int(number))
    return 200, state.version(memory_id, int(number))


def get_versions(state: State, query: Json, body: Json, memory_id: str) -> Answer:
    return 200, page(state.versions(memory_id), query)


def edit_memory(state: State, query: Json, body: Json, memory_id: str) -> Answer:
    need("expected_version" in body and body.keys() - {"expected_version"} <= set(CONTENT))
    need(len(body) > 1)
    current = state.versions(memory_id)[-1]
    need(type(body["expected_version"]) is int)
    if body["expected_version"] != current["version"]:
        raise Problem(409, "version_conflict")
    content = {**current, **{name: body[name] for name in CONTENT if name in body}}
    check_content(content)
    owner = {"kind": "owner", "id": OWNER, "name": None}
    made = state._append(memory_id, content, owner, "user_confirmed")
    state.owner_log("memory.update", "user_confirmed", memory_id=memory_id, version=made["version"])
    return 200, made


def assert_memory(status: str) -> Callable[..., Answer]:
    def handler(state: State, query: Json, body: Json, memory_id: str) -> Answer:
        need(body.keys() == {"version"})
        row = state.version(memory_id, body["version"])
        row["status"] = status
        if status == "user_confirmed":
            later = [r["version"] for r in state.versions(memory_id)[row["version"]:]
                     if r["status"] == "user_confirmed"]  # fmt: skip
            row["superseded_by"] = min(later, default=None)
        state.owner_log("memory.assert", status, memory_id=memory_id, version=row["version"])
        return 200, row

    return handler


def delete_memory(state: State, query: Json, body: Json, memory_id: str) -> Answer:
    state.versions(memory_id)
    del state.memories[memory_id]
    for proposal in list(state.proposals.values()):
        if memory_id in (proposal["target_memory_id"], proposal["result_memory_id"]):
            del state.proposals[proposal["proposal_id"]]
    for grant in state.grants:
        if grant["memory_id"] == memory_id and grant["state"] == "active":
            grant |= {"state": "revoked", "revoked_at": stamp()}
    state.owner_log("memory.delete", "deleted_by_owner", memory_id=memory_id)
    return 204, None


def list_grants(state: State, query: Json, body: Json) -> Answer:
    rows = [state.shown_grant(grant) for grant in state.grants]
    rows.sort(key=lambda row: (row["created_at"], row["grant_id"]), reverse=True)
    names = {name: name for name in ("effective_state", "memory_id", "agent_id")}
    return 200, page(chosen(rows, query, names), query)


def revoke(state: State, query: Json, body: Json, grant_id: str) -> Answer:
    need(not body)
    for grant in state.grants:
        if grant["grant_id"] == grant_id:
            if grant["state"] == "active":
                grant |= {"state": "revoked", "revoked_at": stamp()}
            state.owner_log("grant.revoke", "revoked_by_owner", grant_id=grant_id)
            return 200, state.shown_grant(grant)
    raise Problem(404, "not_found")


def preview_grant(state: State, query: Json, body: Json) -> Answer:
    names = {"agent_id", "memory_id", "version", "fields", "purpose", "action", "duration_seconds"}
    need(names <= body.keys() <= names | {"recipient"})
    own = f"agent:{body['agent_id']}"
    need(body["action"] == "read" or (body["action"] == "disclose" and "recipient" in body))
    need(body["action"] == "disclose" or body.get("recipient", own) == own)
    fields, seconds = body["fields"], body["duration_seconds"]
    need(isinstance(fields, list) and fields and set(fields) <= set(FIELDS))
    need(type(seconds) is int and 1 <= seconds <= 366 * 86400)
    if body["purpose"] not in (PURPOSE, SHARED):
        raise Problem(404, "not_found")
    agent_of(state, body["agent_id"])
    row, now = state.version(body["memory_id"], body["version"]), datetime.now(UTC)
    proposal = {**{name: body[name] for name in names - {"duration_seconds"}}, "recipient": own}
    proposal |= {
        "recipient": body.get("recipient", own), "not_before": stamp(now),
        "fields": [name for name in FIELDS if name in fields],
        "expires_at": stamp(now + timedelta(seconds=seconds)), "access_request_id": None,
    }  # fmt: skip
    return 200, state._bound(proposal, row, row["current_version"])


def add_grant(state: State, query: Json, body: Json) -> Answer:
    need(body.keys() == {"proposal", "digest"} and isinstance(body["proposal"], dict))
    proposal = body["proposal"]
    need(proposal.keys() == PROPOSAL and proposal["access_request_id"] is None)
    row = state.version(proposal["memory_id"], proposal["version"])
    if state._bound(proposal, row, row["current_version"])["digest"] != body["digest"]:
        raise Problem(409, "conflict")
    grant = state.grant_from(proposal)
    return 201, {"grant_id": grant["grant_id"], "state": "active"}


def list_requests(state: State, query: Json, body: Json) -> Answer:
    return 200, page(state.requests, query)


def get_request(state: State, query: Json, body: Json, request_id: str) -> Answer:
    request = state.pending(request_id)
    return 200, {**request, "preview": state.preview(request)}


def approve(state: State, query: Json, body: Json, request_id: str) -> Answer:
    need(body.keys() == {"proposal", "digest"} and isinstance(body["proposal"], dict))
    request, proposal = state.pending(request_id), body["proposal"]
    need(proposal.get("access_request_id") == request_id)
    if request["cannot_approve"]:
        raise Problem(409, "request_outdated")
    fresh = state.preview(request)
    if fresh is None:
        raise Problem(404, "not_found")
    need(proposal.keys() == fresh["proposal"].keys())
    row = state.version(request["memory_id"], request["version"])
    if state._bound(proposal, row, fresh["current_version"])["digest"] != body["digest"]:
        raise Problem(409, "conflict")
    state.requests.remove(request)
    grant = state.grant_from(proposal)
    return 200, {"grant_id": grant["grant_id"], "state": "active"}


def deny(state: State, query: Json, body: Json, request_id: str) -> Answer:
    need(not body)
    state.requests.remove(state.pending(request_id))
    state.owner_log("access.deny", "request_denied_by_owner")
    return 200, {"access_request_id": request_id, "state": "denied"}


def get_audit(state: State, query: Json, body: Json) -> Answer:
    names = {name: name for name in ("result", "action", "memory_id", "grant_id", "proposal_id")}
    rows = chosen(state.audit[::-1], query, {**names, "actor": "actor_kind"})
    answer = page(rows, query, 200)
    state.owner_log("audit.read")
    return 200, answer


def brief(state: State, conversation: Json) -> Json:
    names = ("conversation_id", "title", "created_at", "updated_at")
    busy = conversation["conversation_id"] in state.running
    return {**{name: conversation[name] for name in names}, "busy": busy}


def found_conversation(state: State, conversation_id: str) -> Json:
    if conversation_id not in state.conversations:
        raise Problem(404, "not_found")
    return state.conversations[conversation_id]


def list_conversations(state: State, query: Json, body: Json) -> Answer:
    rows = sorted(state.conversations.values(), key=lambda c: str(c["updated_at"]), reverse=True)
    return 200, page([brief(state, row) for row in rows], query)


def add_conversation(state: State, query: Json, body: Json) -> Answer:
    need(not body)
    return 201, brief(state, state._conversation())


def get_conversation(state: State, query: Json, body: Json, conversation_id: str) -> Answer:
    conversation = found_conversation(state, conversation_id)
    rows = conversation["messages"]
    return 200, {**brief(state, conversation), "messages": rows, "before": None}


def delete_conversation(state: State, query: Json, body: Json, conversation_id: str) -> Answer:
    found_conversation(state, conversation_id)
    if conversation_id in state.running:
        state.running[conversation_id].set()
    del state.conversations[conversation_id]
    return 204, None


def cancel(state: State, query: Json, body: Json, conversation_id: str) -> Answer:
    need(not body)
    found_conversation(state, conversation_id)
    running = state.running.get(conversation_id)
    if running:
        running.set()
    return 200, {"cancelled": running is not None}


def turn(state: State, conversation_id: str, text: str, stop: threading.Event) -> Iterator[Json]:
    """Canned events, marked as such. Yields {"event":..., "data":...}."""

    def event(name: str, **data: Any) -> Json:
        return {"event": name, "data": data}

    sources: list[Json] = []
    yield event("status", status="queued")
    stop.wait(0.3)
    yield event("status", status="searching")
    call = {"call_id": "c1", "tool": "memory_search"}
    yield event("tool_call", **call, state="started", result_count=None, error=None)
    stop.wait(0.4)
    if "/denied" not in text and fixed_id("mem", 1) in state.memories:
        sources = [state._source(fixed_id("mem", 1))]
    yield event("tool_call", **call, state="finished", result_count=None, error=None)
    yield event("status", status="generating")
    if "/error" in text:
        yield event("error", code="model_unavailable", message="No local model is available.")
        return
    said = ""
    words = ("No model wrote this. ", "It is fixed example text ", "that tests ", "live display.")
    for piece in (MARK, *words):
        if stop.wait(3 if "/slow" in text else 0.15):
            break
        said += piece
        if not sources:  # an answer that depends on a memory is held back until it is checked
            yield event("delta", text=piece)
        if "/drop" in text:
            return
    if stop.is_set() and sources:
        said = ""
    message = state._message("assistant", said, sources)
    if stop.is_set():
        message["stop_reason"] = "cancelled"
    if sources:
        yield event("status", status="checking")
        stop.wait(0.3)
    if sources and "/withheld" not in text:
        yield event("sources", sources=sources)
    if "/withheld" in text:
        for name in ("text", "sources", "stop_reason"):
            del message[name]
        message |= {"withheld": True, "reason": "sources_withdrawn"}
    with state.lock:
        if conversation_id in state.conversations:
            conversation = state.conversations[conversation_id]
            conversation["messages"].append(message)
            conversation["updated_at"] = stamp()
    yield event("done", message=message)


ROUTES: list[tuple[str, str, Callable[..., Answer]]] = [
    ("GET", "status", get_status),
    ("GET", "scopes", get_scopes),
    ("GET", "agents", get_agents),
    ("POST", "agents/*/proposing", set_proposing),
    ("POST", "agents/*/requesting", set_requesting),
    ("POST", "agents/*/disable", disable_agent),
    ("GET", "proposals", list_proposals),
    ("GET", "proposals/*", get_proposal),
    ("DELETE", "proposals/*", delete_proposal),
    ("POST", "proposals/*/approve", approve_proposal),
    ("POST", "proposals/*/reject", reject_proposal),
    ("GET", "memories", list_memories),
    ("POST", "memories", add_memory),
    ("GET", "memories/*", get_memory),
    ("PATCH", "memories/*", edit_memory),
    ("DELETE", "memories/*", delete_memory),
    ("GET", "memories/*/versions", get_versions),
    ("POST", "memories/*/confirm", assert_memory("user_confirmed")),
    ("POST", "memories/*/dispute", assert_memory("disputed")),
    ("GET", "grants", list_grants),
    ("POST", "grants", add_grant),
    ("POST", "grants/preview", preview_grant),
    ("POST", "grants/*/revoke", revoke),
    ("GET", "grant-requests", list_requests),
    ("GET", "grant-requests/*", get_request),
    ("POST", "grant-requests/*/approve", approve),
    ("POST", "grant-requests/*/deny", deny),
    ("GET", "audit", get_audit),
    ("GET", "ember/conversations", list_conversations),
    ("POST", "ember/conversations", add_conversation),
    ("GET", "ember/conversations/*", get_conversation),
    ("DELETE", "ember/conversations/*", delete_conversation),
    ("POST", "ember/conversations/*/cancel", cancel),
]


PAGED = {"cursor", "limit"}
QUERIES = {
    ("GET", "memories"): PAGED | {"q", "status", "scope", "kind"},
    ("GET", "scopes"): PAGED,
    ("GET", "agents"): PAGED,
    ("GET", "proposals"): PAGED | {"state", "agent_id"},
    ("GET", "memories/*"): {"version"},
    ("GET", "memories/*/versions"): PAGED,
    ("GET", "grants"): PAGED | {"effective_state", "memory_id", "agent_id"},
    ("GET", "grant-requests"): PAGED,
    ("GET", "audit"): PAGED | {"actor", "result", "action", "memory_id", "grant_id", "proposal_id"},
    ("GET", "ember/conversations"): PAGED,
    ("GET", "ember/conversations/*"): {"before"},
}


def fits(pattern: str, parts: list[str]) -> list[str] | None:
    wanted = pattern.split("/")
    if len(wanted) != len(parts):
        return None
    if any(want not in ("*", part) for want, part in zip(wanted, parts, strict=True)):
        return None
    return [part for want, part in zip(wanted, parts, strict=True) if want == "*"]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: State
    timeout = 60

    def log_message(self, *_: Any) -> None:
        pass  # nothing about requests is logged, as in the real gateway

    def do_GET(self) -> None:
        self._handle()

    do_POST = do_PATCH = do_DELETE = do_PUT = do_HEAD = do_OPTIONS = do_GET

    def _handle(self) -> None:
        url = urlsplit(self.path)
        try:
            port = self.connection.getsockname()[1]
            if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                raise Problem(400, "host_rejected")
            if url.path == "/api/v1" or url.path.startswith("/api/"):
                self._api(url.path, dict(parse_qsl(url.query, keep_blank_values=False)))
            elif self.command != "GET":
                raise Problem(405, "method_not_allowed")
            else:
                self._static(unquote(url.path))
        except Problem as problem:
            self.close_connection = True
            text = "Development fixture: request refused."
            self._send(problem.status, {"error": {"code": problem.code, "message": text}})
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _static(self, path: str) -> None:
        relative = path.lstrip("/") or "index.html"
        root = self.state.args.web.resolve()
        file = root / relative
        hidden = any(part.startswith(".") for part in Path(relative).parts)
        if hidden or file.suffix not in TYPES or not file.is_file() or file.resolve() != file:
            raise Problem(404, "not_found")
        self._write(200, TYPES[file.suffix], file.read_bytes())

    def _body(self) -> Json:
        if self.headers.get("Transfer-Encoding"):
            raise Problem(400, "invalid_request")
        length = self.headers.get("Content-Length", "0")
        need(length.isdigit())
        if int(length) > MAX_BODY:
            raise Problem(413, "body_too_large")
        raw = self.rfile.read(int(length))
        if self.command == "DELETE" and not raw:
            return {}
        if self.headers.get_content_type() != "application/json":
            raise Problem(415, "unsupported_media_type")
        try:
            body = json.loads(raw)
        except ValueError:
            raise Problem(400, "invalid_request") from None
        need(isinstance(body, dict))
        return dict(body)

    def _cookie(self) -> str | None:
        try:
            morsel = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return None
        return morsel.value if morsel else None

    def _session(self) -> Json | None:
        session = self.state.sessions.get(self._cookie() or "")
        # As in the real gateway, the cookie alone is worth nothing.
        known = session and self.headers.get("X-Hearth-CSRF") in session["tabs"]
        return session if session and known and session["ends"] > time.time() else None

    def _api(self, path: str, query: dict[str, str]) -> None:
        state = self.state
        changes = self.command not in ("GET", "HEAD")
        if self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
            raise Problem(403, "origin_rejected")
        if changes and self.headers.get("Origin") != f"http://{self.headers['Host']}":
            raise Problem(403, "origin_rejected")
        body = self._body() if changes else {}
        parts = path.removeprefix("/api/v1").strip("/").split("/")
        session = self._session()
        if parts == ["session"]:
            self._session_call(session, body)
            return
        if session is None:
            raise Problem(401, "unauthenticated")
        self._require_parts(parts)
        if len(parts) == 4 and parts[1] == "conversations" and parts[3] == "messages":
            if self.command != "POST":
                raise Problem(405, "method_not_allowed")
            self._stream(parts[2], body)
            return
        known = False
        for method, pattern, handler in ROUTES:
            arguments = fits(pattern, parts)
            if arguments is None:
                continue
            known = True
            if method == self.command:
                need(query.keys() <= QUERIES.get((method, pattern), set()))
                with state.lock:
                    status, answer = handler(state, query, body, *arguments)
                    answer = copy.deepcopy(answer)
                self._send(status, answer)
                return
        raise Problem(405, "method_not_allowed") if known else Problem(404, "not_found")

    def _require_parts(self, parts: list[str]) -> None:
        args = self.state.args
        if parts[0] == "ember":
            if args.ember != "ok":
                raise Problem(503, "ember_unavailable")
            if parts[-1] == "messages" and args.model != "ok":
                raise Problem(503, "model_unavailable")
        elif parts[0] != "status" and args.core != "ok":
            raise Problem(503, "core_unavailable")

    def _session_call(self, session: Json | None, body: Json) -> None:
        state, cookie = self.state, None
        tab = self.headers.get("X-Hearth-CSRF")
        if self.command == "POST":
            need(body.keys() == {"code"} and isinstance(body["code"], str))
            if re.sub(r"[\s-]", "", body["code"]).upper() != LOGIN_CODE.replace("-", ""):
                raise Problem(401, "login_code_rejected")
            token, seconds = secrets.token_urlsafe(32), state.args.session_seconds
            ends = datetime.now(UTC) + timedelta(seconds=seconds)
            tab = secrets.token_urlsafe(32)
            earlier = state.sessions.pop(self._cookie() or "", {"tabs": []})
            session = {
                "tabs": [*earlier["tabs"], tab],
                "ends": ends.timestamp(),
                "expires_at": stamp(ends),
            }
            state.sessions[token] = session
            cookie = f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict"
        elif self.command == "DELETE":
            if session is None:
                raise Problem(401, "unauthenticated")
            session["ends"] = 0
            self._send(204, None, f"{COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")
            return
        elif self.command != "GET":
            raise Problem(405, "method_not_allowed")
        self._send(200, {
            "authenticated": session is not None,
            "csrf_token": tab if session else None,
            "expires_at": session["expires_at"] if session else None,
            "dev_fixture": True,
        }, cookie)  # fmt: skip

    def _stream(self, conversation_id: str, body: Json) -> None:
        state = self.state
        need(body.keys() == {"text"} and isinstance(body["text"], str))
        need(body["text"].strip() and len(body["text"]) <= 4000)
        with state.lock:
            conversation = found_conversation(state, conversation_id)
            if conversation_id in state.running:
                raise Problem(409, "conversation_busy")
            stop = state.running[conversation_id] = threading.Event()
            conversation["messages"].append(state._message("user", body["text"]))
            conversation["title"] = conversation["title"] or body["text"][:80]
        try:
            self._start(200, "text/event-stream; charset=utf-8", {"Connection": "close"})
            self.close_connection = True
            self.wfile.write(b": development fixture, not inference\n\n")
            for event in turn(state, conversation_id, body["text"], stop):
                data = json.dumps(event["data"], ensure_ascii=False)
                self.wfile.write(f"event: {event['event']}\ndata: {data}\n\n".encode())
                self.wfile.flush()
        finally:
            with state.lock:
                state.running.pop(conversation_id, None)

    def _start(self, status: int, kind: str | None, extra: dict[str, str]) -> None:
        self.send_response(status)
        for name, value in {**HEADERS, **extra}.items():
            self.send_header(name, value)
        if kind:
            self.send_header("Content-Type", kind)
        self.end_headers()

    def _write(self, status: int, kind: str | None, data: bytes, cookie: str | None = None) -> None:
        extra = {} if status == 204 else {"Content-Length": str(len(data))}
        if cookie:
            extra["Set-Cookie"] = cookie
        if self.close_connection:
            extra["Connection"] = "close"
        self._start(status, kind, extra)
        if self.command != "HEAD":
            self.wfile.write(data)

    def _send(self, status: int, answer: Any, cookie: str | None = None) -> None:
        if status == 204:
            self._write(204, None, b"", cookie)
        else:
            data = json.dumps(answer, ensure_ascii=False).encode()
            self._write(status, "application/json", data, cookie)


def make_server(argv: list[str]) -> ThreadingHTTPServer:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--web", type=Path, default=Path("web"), help="folder of static files")
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--core", choices=("ok", "down"), default="ok")
    parser.add_argument("--ember", choices=("ok", "down"), default="ok")
    parser.add_argument(
        "--model", choices=("ok", "loading", "missing", "unavailable"), default="ok"
    )
    parser.add_argument("--session-seconds", type=int, default=12 * 3600)
    args = parser.parse_args(argv)
    handler = type("BoundHandler", (Handler,), {"state": State(args)})
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    server.daemon_threads = True
    return server


def main() -> int:
    server = make_server(sys.argv[1:])
    print(f"DEVELOPMENT FIXTURE (made-up data, no inference): "
          f"http://127.0.0.1:{server.server_address[1]}  login code {LOGIN_CODE}")  # fmt: skip
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
