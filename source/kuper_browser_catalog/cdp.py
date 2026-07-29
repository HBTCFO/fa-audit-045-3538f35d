from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import ssl
import struct
from dataclasses import dataclass
from typing import Any, Mapping, Protocol
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

from .errors import CdpUnavailableError, InvalidInputError


WEBSOCKET_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


@dataclass(frozen=True)
class PageTarget:
    target_id: str
    url: str
    websocket_url: str


class CdpBackend(Protocol):
    def list_pages(self, cdp_endpoint: str) -> tuple[PageTarget, ...]: ...

    def evaluate(
        self,
        target: PageTarget,
        expression: str,
        *,
        timeout: float,
    ) -> Mapping[str, Any]: ...


def validate_cdp_endpoint(cdp_endpoint: str) -> str:
    try:
        parsed = urlsplit(cdp_endpoint)
        port = parsed.port
    except ValueError as exc:
        raise InvalidInputError(
            "CDP endpoint must be an explicit local HTTP host and port."
        ) from exc
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost"}
        or port is None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.password
    ):
        raise InvalidInputError(
            "CDP endpoint must be an explicit local HTTP host and port."
        )
    return f"http://{parsed.hostname}:{port}"


class _WebSocketConnection:
    def __init__(self, websocket_url: str, *, timeout: float) -> None:
        parsed = urlsplit(websocket_url)
        if (
            parsed.scheme not in {"ws", "wss"}
            or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.port is None
            or not parsed.path.startswith("/devtools/page/")
        ):
            raise CdpUnavailableError("CDP page WebSocket URL is invalid.")

        self._parsed = parsed
        self._timeout = timeout
        self._socket: socket.socket | ssl.SSLSocket | None = None

    def __enter__(self) -> "_WebSocketConnection":
        try:
            raw_socket = socket.create_connection(
                (self._parsed.hostname, self._parsed.port),
                timeout=self._timeout,
            )
            raw_socket.settimeout(self._timeout)
            if self._parsed.scheme == "wss":
                context = ssl.create_default_context()
                self._socket = context.wrap_socket(
                    raw_socket,
                    server_hostname=self._parsed.hostname,
                )
            else:
                self._socket = raw_socket
            self._handshake()
            return self
        except (OSError, ValueError) as exc:
            self.close()
            raise CdpUnavailableError(
                "Unable to connect to the CDP page WebSocket."
            ) from exc

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        if self._socket is not None:
            try:
                self._socket.close()
            finally:
                self._socket = None

    def _handshake(self) -> None:
        assert self._socket is not None
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = self._parsed.path
        if self._parsed.query:
            path += f"?{self._parsed.query}"
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {self._parsed.hostname}:{self._parsed.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        self._socket.sendall(request.encode("ascii"))

        response = bytearray()
        while b"\r\n\r\n" not in response:
            chunk = self._socket.recv(4096)
            if not chunk:
                raise CdpUnavailableError("CDP WebSocket handshake was closed.")
            response.extend(chunk)
            if len(response) > 65536:
                raise CdpUnavailableError("CDP WebSocket handshake is too large.")

        header_text = bytes(response).split(b"\r\n\r\n", 1)[0].decode(
            "iso-8859-1"
        )
        lines = header_text.split("\r\n")
        if not lines or " 101 " not in f" {lines[0]} ":
            raise CdpUnavailableError("CDP WebSocket handshake was rejected.")
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                headers[name.casefold()] = value.strip()

        expected_accept = base64.b64encode(
            hashlib.sha1((key + WEBSOCKET_GUID).encode("ascii")).digest()
        ).decode("ascii")
        if headers.get("sec-websocket-accept") != expected_accept:
            raise CdpUnavailableError("CDP WebSocket handshake is invalid.")

    def _recv_exact(self, length: int) -> bytes:
        assert self._socket is not None
        result = bytearray()
        while len(result) < length:
            chunk = self._socket.recv(length - len(result))
            if not chunk:
                raise CdpUnavailableError("CDP WebSocket closed unexpectedly.")
            result.extend(chunk)
        return bytes(result)

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        assert self._socket is not None
        first_byte = 0x80 | opcode
        mask_key = os.urandom(4)
        payload_length = len(payload)
        if payload_length < 126:
            header = bytes((first_byte, 0x80 | payload_length))
        elif payload_length <= 0xFFFF:
            header = bytes((first_byte, 0x80 | 126)) + struct.pack(
                "!H", payload_length
            )
        else:
            header = bytes((first_byte, 0x80 | 127)) + struct.pack(
                "!Q", payload_length
            )
        masked = bytes(
            byte ^ mask_key[index % 4] for index, byte in enumerate(payload)
        )
        self._socket.sendall(header + mask_key + masked)

    def send_json(self, payload: Mapping[str, Any]) -> None:
        self._send_frame(
            0x1,
            json.dumps(
                payload,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8"),
        )

    def receive_json(self) -> Mapping[str, Any]:
        fragments = bytearray()
        receiving_text = False
        while True:
            first, second = self._recv_exact(2)
            final = bool(first & 0x80)
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            payload_length = second & 0x7F
            if payload_length == 126:
                payload_length = struct.unpack("!H", self._recv_exact(2))[0]
            elif payload_length == 127:
                payload_length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask_key = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(payload_length)
            if masked:
                payload = bytes(
                    byte ^ mask_key[index % 4]
                    for index, byte in enumerate(payload)
                )

            if opcode == 0x8:
                raise CdpUnavailableError("CDP WebSocket closed unexpectedly.")
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode == 0x1:
                fragments = bytearray(payload)
                receiving_text = True
            elif opcode == 0x0 and receiving_text:
                fragments.extend(payload)
            else:
                continue

            if final and receiving_text:
                try:
                    value = json.loads(fragments.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise CdpUnavailableError(
                        "CDP WebSocket returned invalid JSON."
                    ) from exc
                if not isinstance(value, Mapping):
                    raise CdpUnavailableError(
                        "CDP WebSocket returned a non-object message."
                    )
                return value


class StdlibCdpBackend:
    """Minimal CDP backend that only discovers pages and evaluates JavaScript."""

    def __init__(self, *, discovery_timeout: float = 5.0) -> None:
        self.discovery_timeout = discovery_timeout

    def list_pages(self, cdp_endpoint: str) -> tuple[PageTarget, ...]:
        endpoint = validate_cdp_endpoint(cdp_endpoint)
        opener = build_opener(ProxyHandler({}))
        try:
            with opener.open(
                f"{endpoint}/json/list",
                timeout=self.discovery_timeout,
            ) as response:
                payload = json.load(response)
        except (OSError, URLError, json.JSONDecodeError) as exc:
            raise CdpUnavailableError(
                "Unable to read the local CDP target list."
            ) from exc

        if not isinstance(payload, list):
            raise CdpUnavailableError("CDP target list has an invalid structure.")

        pages: list[PageTarget] = []
        for item in payload:
            if not isinstance(item, Mapping) or item.get("type") != "page":
                continue
            target_id = item.get("id")
            url = item.get("url")
            websocket_url = item.get("webSocketDebuggerUrl")
            if not all(
                isinstance(value, str) and value
                for value in (target_id, url, websocket_url)
            ):
                continue
            pages.append(
                PageTarget(
                    target_id=target_id,
                    url=url,
                    websocket_url=websocket_url,
                )
            )
        return tuple(pages)

    def evaluate(
        self,
        target: PageTarget,
        expression: str,
        *,
        timeout: float,
    ) -> Mapping[str, Any]:
        command_id = 1
        with _WebSocketConnection(
            target.websocket_url,
            timeout=timeout,
        ) as connection:
            connection.send_json(
                {
                    "id": command_id,
                    "method": "Runtime.evaluate",
                    "params": {
                        "expression": expression,
                        "awaitPromise": True,
                        "returnByValue": True,
                    },
                }
            )
            while True:
                message = connection.receive_json()
                if message.get("id") != command_id:
                    continue
                if message.get("error"):
                    raise CdpUnavailableError(
                        "Runtime.evaluate returned a CDP error."
                    )
                result = message.get("result")
                if not isinstance(result, Mapping):
                    raise CdpUnavailableError(
                        "Runtime.evaluate returned an invalid result."
                    )
                if result.get("exceptionDetails"):
                    raise CdpUnavailableError(
                        "Runtime.evaluate raised an exception."
                    )
                remote = result.get("result")
                if not isinstance(remote, Mapping):
                    raise CdpUnavailableError(
                        "Runtime.evaluate returned an invalid value."
                    )
                value = remote.get("value")
                if not isinstance(value, Mapping):
                    raise CdpUnavailableError(
                        "Runtime.evaluate did not return an object."
                    )
                return value
