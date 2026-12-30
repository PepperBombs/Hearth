"""The core process: two sockets, one thread per connection, one serial gate."""

from __future__ import annotations

import os
import selectors
import signal
import socket
import sqlite3
import sys
import threading
import time
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from . import dispatch, runtime
from .agent_service import AgentService
from .client import peer_uid
from .core import Service, record_refusal
from .errors import HearthError, StorageError
from .gate import Gate, GatedDatabase
from .owner_service import OwnerService
from .protocol import (
    PROTOCOL_VERSION,
    Channel,
    Message,
    ProtocolError,
    failure,
    parse_handshake,
    parse_request,
    success,
)
from .runtime import ChannelAccess
from .wire import Disconnected, Wire


@dataclass(frozen=True)
class Limits:
    agent_connections: int = 32
    connections_per_agent: int = 8
    unauthenticated_per_uid: int = 8  # on the agent socket
    owner_connections: int = 8
    handshake_seconds: float = 5
    frame_seconds: float = 5
    gate_seconds: float = 15
    agent_write_seconds: float = 1  # spent holding the gate
    owner_write_seconds: float = 10
    shutdown_seconds: float = 5


class CoreServer:
    def __init__(
        self,
        database: Path,
        runtime_dir: Path,
        access: dict[Channel, ChannelAccess],
        limits: Limits | None = None,
        *,
        separated: bool = False,
    ) -> None:
        self._separated = separated
        self._limits = limits or Limits()
        self._runtime = runtime_dir
        self._access = access
        gate = Gate(self._limits.gate_seconds)
        self._gate = gate
        self._databases: dict[Channel, GatedDatabase] = {
            "agent": GatedDatabase(database, gate, urgent=False),
            "owner": GatedDatabase(database, gate, urgent=True),
        }
        self._stopping = threading.Event()
        self._registry = threading.Lock()
        self._connections: dict[socket.socket, Channel] = {}
        self._identities: Counter[str] = Counter()
        self._opening: dict[socket.socket, int] = {}  # agent peers without an identity

    # -- life cycle ----------------------------------------------------------------

    def run(self) -> bool:
        """Serve until SIGTERM or SIGINT. False if some request had to be abandoned."""
        waker, wakeup = socket.socketpair()
        waker.setblocking(False)
        wakeup.setblocking(False)
        signal.set_wakeup_fd(waker.fileno())
        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, lambda *_: self._stopping.set())
        listeners: list[tuple[socket.socket, Path, tuple[int, int]]] = []
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(wakeup, selectors.EVENT_READ)
                for channel, access in self._access.items():
                    backlog = self._capacity(channel)
                    listener = runtime.listen(self._runtime, channel, access, backlog)
                    path = Path(listener.getsockname())
                    info = path.lstat()
                    listeners.append((listener, path, (info.st_dev, info.st_ino)))
                    selector.register(listener, selectors.EVENT_READ, channel)
                print("hearth-core: ready", file=sys.stderr, flush=True)
                while not self._stopping.is_set():
                    for key, _ in selector.select():
                        if key.data is not None and isinstance(key.fileobj, socket.socket):
                            self._accept(key.fileobj, key.data)
        finally:
            for listener, path, identity in listeners:
                listener.close()
                with suppress(OSError):
                    info = path.lstat()
                    if (info.st_dev, info.st_ino) == identity:
                        path.unlink()
        return self._drain()

    def _drain(self) -> bool:
        """End idle connections; let running requests commit and answer."""
        with self._registry:
            for sock in self._connections:
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RD)
        deadline = time.monotonic() + self._limits.shutdown_seconds
        while time.monotonic() < deadline:
            with self._registry:
                if not self._connections:
                    return True
            time.sleep(0.01)
        return False

    def _capacity(self, channel: Channel) -> int:
        limits = self._limits
        return limits.agent_connections if channel == "agent" else limits.owner_connections

    def _accept(self, listener: socket.socket, channel: Channel) -> None:
        try:
            sock, _ = listener.accept()
        except BlockingIOError:
            return
        except OSError:
            time.sleep(0.05)  # out of descriptors, or the peer already left
            return
        try:
            uid = peer_uid(sock)
        except OSError:
            sock.close()
            return
        with self._registry:
            full = list(self._connections.values()).count(channel) >= self._capacity(channel)
            if channel == "agent":  # one user must not keep the others out
                pending = list(self._opening.values()).count(uid)
                full = full or pending >= self._limits.unauthenticated_per_uid
            if not full:
                self._connections[sock] = channel
                if channel == "agent":
                    self._opening[sock] = uid
        if full:
            sock.close()
            return
        try:
            threading.Thread(target=self._serve, args=(sock, channel), daemon=True).start()
        except RuntimeError:  # no more threads
            self._forget(sock)

    def _forget(self, sock: socket.socket) -> None:
        with self._registry:
            self._connections.pop(sock, None)
            self._opening.pop(sock, None)
            sock.close()

    # -- one connection --------------------------------------------------------------

    def _serve(self, sock: socket.socket, channel: Channel) -> None:
        wire = Wire(sock, accept_descriptors=channel == "owner")
        identity = None
        try:
            opened = self._open(wire, channel)
            if opened is None:
                return
            service, identity = opened
            while not self._stopping.is_set() and self._answer(wire, channel, service):
                wire.close_descriptors()
        except (OSError, Disconnected):
            pass
        except Exception as error:  # noqa: BLE001 - details could contain stored text
            _report(error)
        finally:
            wire.close_descriptors()
            if identity is not None:
                with self._registry:
                    self._identities[identity] -= 1
            self._forget(sock)

    def _open(self, wire: Wire, channel: Channel) -> tuple[Service, str] | None:
        """Bind the connection to one identity, or refuse it."""
        limits = self._limits
        uid = peer_uid(wire.sock)
        try:
            if uid not in self._access[channel].uids:
                raise ProtocolError("peer_uid_not_allowed")
            message = wire.receive(limits.handshake_seconds)
            if wire.descriptors:
                raise ProtocolError("descriptor_not_allowed")
            service = self._service(channel, parse_handshake(message), uid)
            identity = service.check()
            with self._registry:
                crowded = self._identities[identity] >= limits.connections_per_agent
                if not crowded:
                    self._identities[identity] += 1
                    self._opening.pop(wire.sock, None)
            if crowded:
                service.reject("limit_exceeded", "too_many_connections")
        except (ProtocolError, TimeoutError) as error:
            reason = error.reason if isinstance(error, ProtocolError) else "handshake_timeout"
            wire.close_descriptors()
            with suppress(StorageError, sqlite3.Error):
                record_refusal(self._databases[channel], reason, peer_uid=uid)
            code = "unauthenticated" if reason == "peer_uid_not_allowed" else "invalid_request"
            self._send(wire, channel, failure("", HearthError(code)))
            return None
        except HearthError as error:
            self._send(wire, channel, failure("", error))
            return None
        try:
            self._send(wire, channel, success("", {"protocol": PROTOCOL_VERSION}))
        except Disconnected:
            with self._registry:
                self._identities[identity] -= 1
            raise
        return service, identity

    def _service(self, channel: Channel, credential: str, uid: int) -> Service:
        kind = AgentService if channel == "agent" else OwnerService
        return kind(
            self._databases[channel], credential, peer_uid=uid, separated=self._separated
        )

    def _answer(self, wire: Wire, channel: Channel, service: Service) -> bool:
        """Handle one request. False ends the connection."""
        try:
            request = parse_request(wire.receive(self._limits.frame_seconds, idle=True))
        except (ProtocolError, TimeoutError) as error:
            wire.close_descriptors()
            reason = error.reason if isinstance(error, ProtocolError) else "frame_timeout"
            request_id = error.request_id if isinstance(error, ProtocolError) else ""
            code = "forbidden" if reason == "descriptor_not_allowed" else "invalid_request"
            try:
                service.reject(code, reason)
            except HearthError as denied:
                self._send(wire, channel, failure(request_id, denied))
            return False
        if self._stopping.is_set():
            return False
        try:
            dispatch.checked(service, channel, request, len(wire.descriptors))
            if isinstance(service, OwnerService):
                result = dispatch.run_owner(service, request, wire.descriptors)
                self._send(wire, channel, success(request.id, result))
                return True
            assert isinstance(service, AgentService)
            # Final checks, their audit and the write are one step: a revocation
            # commits either before the checks or after the response is written.
            with self._gate.hold():
                result = dispatch.run_agent(service, request)
                self._send(wire, channel, success(request.id, result))
            return True
        except HearthError as error:
            refusal = error
        except StorageError:
            refusal = HearthError("unavailable")
        except Disconnected:
            raise
        except Exception as error:  # noqa: BLE001 - details could contain stored text
            _report(error)
            refusal = HearthError("internal_error")
        self._send(wire, channel, failure(request.id, refusal))
        return refusal.code != "unauthenticated"

    def _send(self, wire: Wire, channel: Channel, message: Message) -> None:
        """A peer that does not take its response in time is disconnected."""
        limits = self._limits
        timeout = limits.agent_write_seconds if channel == "agent" else limits.owner_write_seconds
        try:
            wire.send(message, timeout)
        except OSError:
            raise Disconnected from None


def _report(error: Exception) -> None:
    print(f"hearth-core: internal error: {type(error).__name__}", file=sys.stderr, flush=True)


def leave(clean: bool) -> int:
    """An abandoned request is rolled back by SQLite when the database is next opened."""
    if not clean:
        os._exit(1)
    return 0
