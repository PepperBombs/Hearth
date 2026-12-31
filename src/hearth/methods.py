"""The explicit method allowlist of each socket, with strict parameter schemas.

Every schema refuses unknown parameters, so a caller cannot name an identity.
``writes`` marks methods whose lost response must be reported as
``outcome_unknown``. ``descriptor`` marks methods that take exactly one file
descriptor; all others take none.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import model
from .protocol import Channel

Schema = dict[str, Any]


@dataclass(frozen=True)
class Method:
    schema: Schema
    writes: bool = False
    descriptor: bool = False
    description: str = ""


_STRING: Schema = {"type": "string"}
_POSITIVE: Schema = {"type": "integer", "minimum": 1}
_UID: Schema = {"type": "integer", "minimum": 0, "maximum": model.MAX_UID}
_FIELDS: Schema = {
    "type": "array",
    "items": {"type": "string", "enum": list(model.FIELDS)},
    "minItems": 1,
    "description": "Fields to receive. All of them must be approved.",
}
_PURPOSE: Schema = {
    "type": "string",
    "description": "Declared purpose. It must equal the approved one. It is audited, not proven.",
}
_CONTENT: dict[str, Schema] = {
    "kind": {"type": "string", "enum": list(model.KINDS)},
    "title": _STRING,
    "body": _STRING,
    "evidence": {"type": "string", "description": "Where this came from."},
    "occurred_at": {"type": "string", "description": "ISO 8601 time with offset."},
}
_AGENT_CONTENT: dict[str, Schema] = {
    **_CONTENT,
    "assertion": {
        "type": "string",
        "description": "agent_claim (default) or inference. Agents cannot confirm for the owner.",
    },
}
_PAGING: dict[str, Schema] = {
    "purpose": _PURPOSE,
    "scope": _STRING,
    "limit": {"type": "integer", "minimum": 1, "maximum": model.MAX_PAGE},
    "cursor": _STRING,
}


def _object(required: list[str], properties: dict[str, Schema]) -> Schema:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


AGENT_METHODS: dict[str, Method] = {
    "memory_add": Method(
        _object(["scope", "kind", "title", "body"], {"scope": _STRING, **_AGENT_CONTENT}),
        writes=True,
        description="Record a new memory as your claim or inference.",
    ),
    "memory_update": Method(
        _object(
            ["memory_id", "expected_version", "kind", "title", "body"],
            {"memory_id": _STRING, "expected_version": _POSITIVE, **_AGENT_CONTENT},
        ),
        writes=True,
        description="Add a version to a memory you wrote."
        " Fails if expected_version is not current.",
    ),
    "memory_get": Method(
        _object(
            ["memory_id", "version", "fields", "purpose"],
            {"memory_id": _STRING, "version": _POSITIVE, "fields": _FIELDS, "purpose": _PURPOSE},
        ),
        description="Read approved fields of one memory version.",
    ),
    "memory_search": Method(
        _object(["query", "purpose"], {"query": _STRING, **_PAGING}),
        description="Find text in approved memories. Terms separated by spaces must all match."
        " Works for one- and two-character Chinese words.",
    ),
    "memory_list": Method(
        _object(["purpose"], _PAGING), description="List approved memories, newest first."
    ),
    "memory_disclose": Method(
        _object(
            ["memory_id", "version", "fields", "purpose", "recipient"],
            {
                "memory_id": _STRING,
                "version": _POSITIVE,
                "fields": _FIELDS,
                "purpose": _PURPOSE,
                "recipient": {"type": "string", "description": "provider:<name> or agent:<id>"},
            },
        ),
        description="Obtain fields in order to pass them to another recipient. Needs an approval"
        " for that recipient in addition to your own read approval.",
    ),
    "access_request": Method(
        _object(
            ["memory_id", "version", "fields", "purpose"],
            {
                "memory_id": _STRING,
                "version": _POSITIVE,
                "fields": _FIELDS,
                "purpose": _PURPOSE,
                "action": {"type": "string", "enum": list(model.ACTIONS)},
                "recipient": {"type": "string", "description": "Only for action=disclose."},
                "duration_seconds": _POSITIVE,
            },
        ),
        writes=True,
        description="Ask the owner for access. This grants nothing, and the reply does not say"
        " whether the memory exists.",
    ),
}


def _cursor(*items: Schema) -> dict[str, Schema]:
    """Sort key of the last row already received; the next page starts after it."""
    return {
        "cursor": {
            "type": "array",
            "prefixItems": list(items),
            "minItems": len(items),
            "maxItems": len(items),
        }
    }


_AGENT: dict[str, Schema] = {"agent_id": _STRING}
_MEMORY: dict[str, Schema] = {"memory_id": _STRING}
_LABEL: dict[str, Schema] = {"root_label": _STRING}
_REQUEST: dict[str, Schema] = {"access_request_id": _STRING}
_TERMS: dict[str, Schema] = {
    **_AGENT,
    **_MEMORY,
    "version": _POSITIVE,
    "fields": {"type": "array", "items": _STRING, "minItems": 1},
    "purpose": _STRING,
    "action": {"type": "string", "enum": list(model.ACTIONS)},
    "recipient": _STRING,
}
_PROPOSAL = _object(
    [*_TERMS, "not_before", "expires_at", "access_request_id"],
    {
        **_TERMS,
        "not_before": _STRING,
        "expires_at": _STRING,
        "access_request_id": {"type": ["string", "null"]},
    },
)

OWNER_METHODS: dict[str, Method] = {
    "core_status": Method(_object([], {})),
    "agent_add": Method(
        _object(
            ["name", "model_provider"],
            {
                "name": _STRING,
                "model_provider": _STRING,
                "write_scopes": {"type": "array", "items": _STRING},
                "uid": _UID,
            },
        ),
        writes=True,
    ),
    "agent_rotate": Method(_object(["agent_id"], _AGENT), writes=True),
    "agent_disable": Method(_object(["agent_id"], _AGENT), writes=True),
    "agent_bind": Method(_object(["agent_id", "uid"], {**_AGENT, "uid": _UID}), writes=True),
    "agent_unbind": Method(_object(["agent_id"], _AGENT), writes=True),
    "agent_provider": Method(
        _object(["agent_id", "model_provider"], {**_AGENT, "model_provider": _STRING}),
        writes=True,
    ),
    "agent_list": Method(_object([], _cursor(_STRING))),
    "purpose_add": Method(_object(["purpose"], {"purpose": _STRING}), writes=True),
    "provider_add": Method(_object(["recipient"], {"recipient": _STRING}), writes=True),
    "memory_add": Method(
        _object(["scope", "kind", "title", "body"], {"scope": _STRING, **_CONTENT}), writes=True
    ),
    "memory_update": Method(
        _object(
            ["memory_id", "expected_version", "kind", "title", "body"],
            {**_MEMORY, "expected_version": _POSITIVE, **_CONTENT},
        ),
        writes=True,
    ),
    "memory_get": Method(_object(["memory_id"], {**_MEMORY, "version": _POSITIVE})),
    "memory_history": Method(_object(["memory_id"], {**_MEMORY, **_cursor(_POSITIVE)})),
    "memory_search": Method(_object([], {"query": _STRING, **_cursor(_STRING, _STRING)})),
    "memory_assert": Method(
        _object(
            ["memory_id", "version", "status"],
            {**_MEMORY, "version": _POSITIVE, "status": _STRING},
        ),
        writes=True,
    ),
    "memory_delete": Method(_object(["memory_id"], _MEMORY), writes=True),
    "request_list": Method(_object([], _cursor(_STRING, _STRING))),
    "request_deny": Method(_object(["access_request_id"], _REQUEST), writes=True),
    "request_preview": Method(_object(["access_request_id"], _REQUEST)),
    "grant_preview": Method(
        _object(
            ["agent_id", "memory_id", "version", "fields", "purpose", "duration_seconds"],
            {**_TERMS, "duration_seconds": _POSITIVE},
        )
    ),
    # The digest binds the approval to exactly what the preview returned.
    "grant_approve": Method(
        _object(["proposal", "digest"], {"proposal": _PROPOSAL, "digest": _STRING}), writes=True
    ),
    "grant_list": Method(_object([], _cursor(_STRING, _STRING))),
    "grant_revoke": Method(_object(["grant_id"], {"grant_id": _STRING}), writes=True),
    "audit_read": Method(
        _object(
            [],
            {
                "after": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
            },
        )
    ),
    "source_authorize": Method(
        _object(
            ["root_label", "path", "scope", "kind"],
            {**_LABEL, "path": _STRING, "scope": _STRING, "kind": _STRING},
        ),
        writes=True,
    ),
    "source_revoke": Method(_object(["root_label"], _LABEL), writes=True),
    "source_path": Method(_object(["root_label"], _LABEL)),
    "markdown_import": Method(_object(["root_label"], _LABEL), writes=True, descriptor=True),
    # Only the file behind the descriptor changes, and the client discards it on failure.
    "bundle_export": Method(_object([], {}), descriptor=True),
    "bundle_import": Method(_object([], {}), writes=True, descriptor=True),
}

METHODS: dict[Channel, dict[str, Method]] = {"agent": AGENT_METHODS, "owner": OWNER_METHODS}
