"""IPC contract, version 1: framing and message types shared by core and clients.

The specification is docs/IPC.md. This module opens no file and knows nothing
about storage, so the thin clients can import it.
"""

from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass
from typing import Any, Literal, NoReturn

from .errors import MESSAGES, HearthError

PROTOCOL_VERSION = 1
MAX_FRAME_BYTES = 1_048_576
HEADER = struct.Struct(">I")
MAX_CREDENTIAL_CHARS = 256

Channel = Literal["agent", "owner"]
Message = dict[str, Any]

_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class ProtocolError(Exception):
    """The peer broke the contract. ``reason`` is a fixed code, safe to audit."""

    def __init__(self, reason: str, request_id: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.request_id = request_id  # the caller's own id, when it was readable


@dataclass(frozen=True)
class Request:
    id: str
    method: str
    params: Message


# -- frames ------------------------------------------------------------------------


def encode_frame(message: Message) -> bytes:
    try:
        payload = json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except UnicodeEncodeError:
        # A lone surrogate stays escaped, so the core can refuse and audit it.
        payload = json.dumps(message, allow_nan=False).encode("ascii")
    if len(payload) > MAX_FRAME_BYTES:
        raise ProtocolError("oversized_frame")
    return HEADER.pack(len(payload)) + payload


def frame_size(header: bytes) -> int:
    size: int = HEADER.unpack(header)[0]
    if not 0 < size <= MAX_FRAME_BYTES:
        raise ProtocolError("oversized_frame" if size else "malformed_frame")
    return size


def decode_payload(payload: bytes) -> Message:
    try:
        message = json.loads(
            payload.decode("utf-8"),
            object_pairs_hook=_no_duplicates,
            parse_constant=_no_constants,
        )
    except (ValueError, RecursionError):
        raise ProtocolError("malformed_frame") from None
    if not isinstance(message, dict):
        raise ProtocolError("malformed_frame")
    return message


def _no_duplicates(pairs: list[tuple[str, Any]]) -> Message:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("duplicate key")
    return found


def _no_constants(_token: str) -> NoReturn:
    raise ValueError("not JSON")


# -- messages ----------------------------------------------------------------------


def handshake(credential: str) -> Message:
    return {"protocol": PROTOCOL_VERSION, "credential": credential}


def parse_handshake(message: Message) -> str:
    """Return the credential. The channel is never part of the message."""
    if message.keys() != {"protocol", "credential"}:
        raise ProtocolError("malformed_handshake")
    if type(message["protocol"]) is not int or message["protocol"] != PROTOCOL_VERSION:
        raise ProtocolError("protocol_unsupported")
    credential = message["credential"]
    if not isinstance(credential, str) or not 0 < len(credential) <= MAX_CREDENTIAL_CHARS:
        raise ProtocolError("malformed_handshake")
    return credential


def request(request_id: str, method: str, params: Message) -> Message:
    return {"id": request_id, "method": method, "params": params}


def parse_request(message: Message) -> Request:
    """Exactly three fields: a claimed identity beside them is refused, not ignored."""
    request_id = message.get("id")
    if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
        raise ProtocolError("malformed_request")
    if message.keys() != {"id", "method", "params"}:
        raise ProtocolError("unexpected_request_field", request_id)
    method, params = message["method"], message["params"]
    if not isinstance(method, str) or not isinstance(params, dict):
        raise ProtocolError("malformed_request", request_id)
    return Request(request_id, method, params)


def success(request_id: str, result: Message) -> Message:
    return {"id": request_id, "ok": True, "result": result}


def failure(request_id: str, error: HearthError) -> Message:
    return {
        "id": request_id,
        "ok": False,
        "error": {
            "code": error.code,
            "message": error.message,
            "request_id": error.request_id,
        },
    }


def parse_response(message: Message, request_id: str) -> Message:
    """Return the result, or raise the ``HearthError`` the core sent."""
    if message.get("id") != request_id:
        raise ProtocolError("response_mismatch")
    if message.get("ok") is True and isinstance(message.get("result"), dict):
        result: Message = message["result"]
        return result
    error = message.get("error")
    if message.get("ok") is not False or not isinstance(error, dict):
        raise ProtocolError("malformed_response")
    code, text, audit_id = error.get("code"), error.get("message"), error.get("request_id")
    if code not in MESSAGES or not isinstance(text, str):
        raise ProtocolError("malformed_response")
    raise HearthError(code, audit_id if isinstance(audit_id, str) else None, message=text)
