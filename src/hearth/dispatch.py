"""Maps allowlisted methods to use cases. Parameters are validated here first."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import asdict
from typing import Any

from jsonschema import Draft202012Validator

from . import integration
from .agent_service import AgentService
from .contracts import BundleError
from .core import Service
from .errors import MESSAGES, HearthError
from .methods import METHODS, REMOVED_WRITES, Method
from .owner_service import ApprovalPreview, GrantProposal, OwnerService
from .protocol import Channel, Message, Request

# Leaves room in a frame for one more row of the largest possible size.
PAGE_BYTES = 512 * 1024

Row = dict[str, Any]
Key = list[Any]

_VALIDATORS = {
    channel: {name: Draft202012Validator(method.schema) for name, method in methods.items()}
    for channel, methods in METHODS.items()
}


def checked(service: Service, channel: Channel, request: Request, descriptors: int) -> Method:
    """Refuse, with an audit row, anything outside this socket's allowlist."""
    if isinstance(service, AgentService) and request.method in REMOVED_WRITES:
        service.refuse_write(REMOVED_WRITES[request.method])
    method = METHODS[channel].get(request.method)
    if method is None:
        service.reject("forbidden", "tool_not_available")
    if descriptors != int(method.descriptor):
        service.reject("invalid_request", "descriptor_count")
    if not _VALIDATORS[channel][request.method].is_valid(request.params):
        service.reject("invalid_request", "arguments_do_not_match_schema")
    return method


# -- agent -------------------------------------------------------------------------


def _get(agent: AgentService, before_upgrade: bool = False, **params: Any) -> Message:
    if before_upgrade:
        agent.check_before_upgrade(**params)
    return agent.deliver(agent.prepare_read(**params))


def _disclose(agent: AgentService, **params: Any) -> Message:
    return agent.deliver(agent.prepare_disclosure(**params))


AGENT: dict[str, Callable[..., Message]] = {
    "memory_get": _get,
    "memory_search": AgentService.search_memories,
    "memory_list": AgentService.list_memories,
    "memory_disclose": _disclose,
    "access_request": AgentService.request_access,
    "memory_propose": AgentService.propose_memory,
    "memory_propose_update": AgentService.propose_update,
    "agent_profile": AgentService.profile,
}


# -- owner -------------------------------------------------------------------------


def _done(_result: None) -> Message:
    return {}


def _page(rows: Iterable[Row], key: Callable[[Row], Key]) -> Message:
    """As many rows as fit in one frame, and the key to continue after."""
    items: list[Row] = []
    size = 0
    for row in rows:
        size += len(json.dumps(row, ensure_ascii=False).encode())
        if items and size > PAGE_BYTES:
            return {"items": items, "next": key(items[-1])}
        items.append(row)
    return {"items": items, "next": None}


def _ascending(rows: list[Row], cursor: Key | None, *columns: str) -> Message:
    def key(row: Row) -> Key:
        return [row[name] for name in columns]

    return _page((row for row in rows if cursor is None or key(row) > cursor), key)


def _search(owner: OwnerService, query: str | None = None, cursor: Key | None = None) -> Message:
    def follows(row: Row) -> bool:  # newest first, then by id
        if cursor is None:
            return True
        created, memory_id = row["created_at"], row["memory_id"]
        return bool(created < cursor[0] or (created == cursor[0] and memory_id > cursor[1]))

    rows = (row for row in owner.search_memories(query) if follows(row))
    return _page(rows, lambda row: [row["created_at"], row["memory_id"]])


def _audit(owner: OwnerService, after: int = 0, limit: int = 1000) -> Message:
    rows = owner.read_audit(after=after, limit=limit)
    page = _page(rows, lambda row: [row["seq"]])
    if page["next"] is None and len(rows) == limit:
        page["next"] = [rows[-1]["seq"]]
    return page


def _shown(preview: ApprovalPreview) -> Message:
    return asdict(preview)


def _approve(owner: OwnerService, proposal: Message, digest: str) -> Message:
    exact = GrantProposal(**{**proposal, "fields": tuple(proposal["fields"])})
    return {"grant_id": owner.approve_proposal(exact, digest)}


def _import_markdown(owner: OwnerService, fd: int, root_label: str) -> Message:
    report = asdict(integration.import_markdown(owner, root_label, fd))
    # Issues are unbounded, so list what fits and count the rest.
    shown = _page(report["issues"], lambda _row: [])["items"]
    return {**report, "issues": shown, "issues_omitted": len(report["issues"]) - len(shown)}


def _export(owner: OwnerService, fd: int) -> Message:
    integration.export_bundle(owner, fd)
    return {}


def _import_bundle(owner: OwnerService, fd: int) -> Message:
    return asdict(integration.import_bundle(owner, fd))


OWNER: dict[str, Callable[..., Message]] = {
    "core_status": OwnerService.status,
    "agent_add": lambda o, **p: dict(o.register_agent(**p)),
    "agent_rotate": lambda o, agent_id: {"token": o.rotate_agent_credential(agent_id)},
    "agent_disable": lambda o, agent_id: _done(o.disable_agent(agent_id)),
    "agent_bind": lambda o, **p: _done(o.bind_agent(**p)),
    "agent_unbind": lambda o, agent_id: _done(o.unbind_agent(agent_id)),
    "agent_provider": lambda o, **p: _done(o.set_model_provider(**p)),
    "agent_purpose": lambda o, **p: _done(o.set_agent_purpose(**p)),
    "agent_proposing": lambda o, **p: _done(o.set_proposing(**p)),
    "agent_requesting": lambda o, **p: _done(o.set_requesting(**p)),
    "agent_list": lambda o, cursor=None: _ascending(o.list_agents(), cursor, "agent_id"),
    "purpose_add": lambda o, purpose: _done(o.add_purpose(purpose)),
    "provider_add": lambda o, recipient: _done(o.add_provider(recipient)),
    "memory_add": OwnerService.add_memory,
    "memory_update": OwnerService.update_memory,
    "memory_get": OwnerService.get_memory,
    "memory_history": lambda o, memory_id, cursor=None: _ascending(
        o.history(memory_id), cursor, "version"
    ),
    "memory_search": _search,
    "memory_assert": lambda o, **p: _done(o.set_assertion(**p)),
    "memory_delete": lambda o, memory_id: _done(o.delete_memory(memory_id)),
    "proposal_list": lambda o, cursor=None: _ascending(
        o.list_proposals(), cursor, "created_at", "proposal_id"
    ),
    "proposal_get": OwnerService.get_proposal,
    "proposal_approve": OwnerService.accept_proposal,
    "proposal_reject": lambda o, proposal_id: _done(o.reject_proposal(proposal_id)),
    "proposal_delete": lambda o, proposal_id: _done(o.delete_proposal(proposal_id)),
    "request_list": lambda o, cursor=None: _ascending(
        o.list_access_requests(), cursor, "created_at", "access_request_id"
    ),
    "request_deny": lambda o, access_request_id: _done(o.deny_access_request(access_request_id)),
    "request_preview": lambda o, access_request_id: _shown(
        o.preview_grant(o.proposal_from_request(access_request_id))
    ),
    "grant_preview": lambda o, **p: _shown(o.preview_grant(o.propose(**p))),
    "grant_approve": _approve,
    "grant_list": lambda o, cursor=None: _ascending(
        o.list_grants(), cursor, "created_at", "grant_id"
    ),
    "grant_revoke": lambda o, grant_id: _done(o.revoke_grant(grant_id)),
    "audit_read": _audit,
    "source_authorize": lambda o, **p: _done(o.authorize_source_root(**p)),
    "source_revoke": lambda o, root_label: _done(o.revoke_source_root(root_label)),
    "source_path": lambda o, root_label: {"path": o.source_root_path(root_label)},
    "markdown_import": _import_markdown,
    "bundle_export": _export,
    "bundle_import": _import_bundle,
}


def run_agent(agent: AgentService, request: Request) -> Message:
    return AGENT[request.method](agent, **request.params)


def run_owner(owner: OwnerService, request: Request, descriptors: list[int]) -> Message:
    try:
        return OWNER[request.method](owner, *descriptors, **request.params)
    except BundleError as error:
        raise _refused_bundle(owner, error.code) from None


def _refused_bundle(owner: OwnerService, reason: str) -> HearthError:
    try:
        owner.reject("invalid_bundle", f"bundle_{reason}")
    except HearthError as refusal:
        if refusal.code != "invalid_bundle":
            return refusal
        text = f"{MESSAGES['invalid_bundle']} ({reason})"
        return HearthError("invalid_bundle", refusal.request_id, message=text)
