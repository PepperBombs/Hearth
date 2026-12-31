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
    "description": "Declared purpose. It must equal the approved one. It is audited, not proven."
    " Without it the one the owner set for this agent is used.",
}
_CONTENT: dict[str, Schema] = {
    "kind": {"type": "string", "enum": list(model.KINDS)},
    "title": _STRING,
    "body": _STRING,
    "evidence": {"type": "string", "description": "Where this came from."},
    "occurred_at": {"type": "string", "description": "ISO 8601 time with offset."},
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
    "memory_get": Method(
        {
            **_object(
                ["memory_id", "version"],
                {
                    "memory_id": _STRING, "version": _POSITIVE, "fields": _FIELDS,
                    "purpose": _PURPOSE,
                    # Asks about old approvals instead, and never gets content. For Ember.
                    "before_upgrade": {"const": True},
                },
            ),
            "dependentRequired": {"before_upgrade": ["fields"]},
        },  # fmt: skip
        description="Read one memory version: every field you may receive, or only those you name.",
    ),
    "memory_search": Method(
        _object(
            ["query"],
            {
                "query": _STRING,
                "match": {
                    "type": "string",
                    "enum": ["all", "any"],
                    "description": "all (default): every word. any: if nothing has every word,"
                    " what has a part of them, with the words it lacks.",
                },
                **_PAGING,
            },
        ),
        description="Find text in approved memories. Works for one- and two-character Chinese"
        " words.",
    ),
    "memory_list": Method(
        _object([], _PAGING), description="List approved memories, newest first."
    ),
    "memory_disclose": Method(
        _object(
            ["memory_id", "version", "fields", "recipient"],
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
            ["memory_id", "version", "fields"],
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
        description="Ask the owner for access, if the owner allows you to ask. This grants"
        " nothing, and the reply does not say whether the memory exists.",
    ),
    "memory_propose": Method(
        _object(["scope", "kind", "title", "body"], {"scope": _STRING, **_CONTENT}),
        writes=True,
        description="Propose a new memory. The owner decides. The reply does not say whether"
        " something similar exists.",
    ),
    "memory_propose_update": Method(
        _object(
            ["memory_id", "base_version", "kind", "title", "body"],
            {
                "memory_id": _STRING,
                "base_version": _POSITIVE,
                **_CONTENT,
                "purpose": _PURPOSE,
            },
        ),
        writes=True,
        description="Propose a change to a memory version you can read. The owner decides.",
    ),
    "agent_profile": Method(
        _object([], {}), description="Your own registration: name, purpose, what you may ask for."
    ),
}

# Agents used to write memories with these. The names still get an answer, which is always
# the same one and comes before anything in the call is looked at.
REMOVED_WRITES = {"memory_add": "memory.add", "memory_update": "memory.update"}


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
_PROPOSED: dict[str, Schema] = {"proposal_id": _STRING}
# Only what the owner changes. null removes an optional field.
_CORRECTION: dict[str, Schema] = {
    "kind": _STRING,
    "title": _STRING,
    "body": _STRING,
    "evidence": {"type": ["string", "null"]},
    "occurred_at": {"type": ["string", "null"]},
}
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
                "purpose": _STRING,
                "propose_scopes": {"type": "array", "items": _STRING},
                "may_request_access": {"type": "boolean"},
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
    "agent_purpose": Method(
        _object(["agent_id", "purpose"], {**_AGENT, "purpose": _STRING}), writes=True
    ),
    "agent_proposing": Method(
        _object(
            ["agent_id", "scope", "allowed"],
            {**_AGENT, "scope": _STRING, "allowed": {"type": "boolean"}},
        ),
        writes=True,
    ),
    "agent_requesting": Method(
        _object(["agent_id", "allowed"], {**_AGENT, "allowed": {"type": "boolean"}}), writes=True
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
    "proposal_list": Method(_object([], _cursor(_STRING, _STRING))),
    "proposal_get": Method(_object(["proposal_id"], _PROPOSED)),
    # The digest binds the decision to exactly what proposal_get returned.
    "proposal_approve": Method(
        _object(
            ["proposal_id", "digest", "revoke_older_grants"],
            {
                **_PROPOSED,
                "digest": _STRING,
                "revoke_older_grants": {"type": "boolean"},
                "replaces_memory_id": _STRING,
                "correction": {**_object([], _CORRECTION), "minProperties": 1},
            },
        ),
        writes=True,
    ),
    "proposal_reject": Method(_object(["proposal_id"], _PROPOSED), writes=True),
    "proposal_delete": Method(_object(["proposal_id"], _PROPOSED), writes=True),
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
