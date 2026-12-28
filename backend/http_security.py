"""Origin, client IP and trusted reverse proxy helpers (standard library only).

Security model
--------------
* Forwarded headers (``X-Forwarded-For``, ``X-Forwarded-Proto``,
  ``X-Forwarded-Host``, ``X-Forwarded-Port``) are honoured **only** when the
  direct peer address belongs to ``DOCUMENT_MANAGER_TRUSTED_PROXIES``
  (comma-separated IP addresses or CIDR networks, empty by default).
* ``DOCUMENT_MANAGER_PUBLIC_ORIGIN``, when set, is the single expected origin
  for CSRF checks and takes priority over request/forwarded headers.
* Ambiguous or malformed forwarded values from a trusted proxy fail closed:
  the expected origin becomes ``None`` and cookie-authenticated state changes
  are rejected with ``403``.
"""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass
from typing import Iterable, Sequence
from urllib.parse import urlsplit

PUBLIC_ORIGIN_ENV = "DOCUMENT_MANAGER_PUBLIC_ORIGIN"
# Render.com automatically exposes the public HTTPS URL of a web service.
RENDER_EXTERNAL_URL_ENV = "RENDER_EXTERNAL_URL"
TRUSTED_PROXIES_ENV = "DOCUMENT_MANAGER_TRUSTED_PROXIES"
DEFAULT_PORTS = {"http": 80, "https": 443}
_IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
_IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

Origin = tuple[str, str, int]


class SecurityConfigError(ValueError):
    """Invalid value of a security-related environment variable."""


@dataclass(frozen=True)
class SecuritySettings:
    public_origin: Origin | None
    trusted_proxies: tuple[_IPNetwork, ...]


def _normalize_host(raw: str | None) -> str | None:
    if not raw:
        return None
    host = raw.strip().lower()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host:
        return None
    if any(ch.isspace() or ch in "/\\@?#" for ch in host):
        return None
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:
            host = host.encode("idna").decode("ascii").rstrip(".")
        except UnicodeError:
            return None
        if not host or len(host) > 253:
            return None
        if any(not _HOST_LABEL.match(label) for label in host.split(".")):
            return None
    else:
        host = str(ip)
    return host


def parse_origin(value: str | None) -> Origin | None:
    """Parse ``scheme://host[:port]`` into a canonical ``(scheme, host, port)``.

    Paths (except an optional single ``/``), queries, fragments and credentials
    are rejected. Default ports are normalized (http 80, https 443).
    """
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or raw.lower() == "null":
        return None
    try:
        parts = urlsplit(raw)
        explicit_port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return None
    host = _normalize_host(parts.hostname)
    if host is None:
        return None
    port = DEFAULT_PORTS[scheme] if explicit_port is None else explicit_port
    if not 1 <= port <= 65535:
        return None
    return scheme, host, port


def _parse_forwarded_authority(raw: str, scheme: str) -> tuple[str, int] | None:
    """Parse ``host[:port]`` from X-Forwarded-Host; None when unsafe/ambiguous."""
    text = raw.strip()
    if not text or any(ch.isspace() for ch in text):
        return None
    if "://" in text or any(ch in text for ch in "/\\@?#"):
        return None
    try:
        parts = urlsplit("//" + text)
        explicit_port = parts.port
    except ValueError:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    host = _normalize_host(parts.hostname)
    if host is None:
        return None
    if explicit_port is not None and not 1 <= explicit_port <= 65535:
        return None
    port = DEFAULT_PORTS[scheme] if explicit_port is None else explicit_port
    return host, port


def load_trusted_proxies(raw: str | None = None) -> tuple[_IPNetwork, ...]:
    """Parse ``DOCUMENT_MANAGER_TRUSTED_PROXIES`` (strict IP/CIDR list)."""
    if raw is None:
        raw = os.environ.get(TRUSTED_PROXIES_ENV, "")
    networks: list[_IPNetwork] = []
    for token in raw.split(","):
        token = token.strip()
        if not token:
            continue
        try:
            networks.append(ipaddress.ip_network(token, strict=False))
        except ValueError as exc:
            raise SecurityConfigError(
                f"{TRUSTED_PROXIES_ENV}: некорректный IP-адрес или сеть «{token}»"
            ) from exc
    return tuple(networks)


def load_public_origin(raw: str | None = None) -> Origin | None:
    """Parse ``DOCUMENT_MANAGER_PUBLIC_ORIGIN``; raise on an invalid value.

    When the explicit variable is empty, ``RENDER_EXTERNAL_URL`` (set by
    Render.com for every web service) is used as a fallback, so cookie-based
    CSRF checks work on Render without hard-coding the service URL.
    """
    env_name = PUBLIC_ORIGIN_ENV
    if raw is None:
        raw = os.environ.get(PUBLIC_ORIGIN_ENV, "")
        if not raw.strip():
            env_name = RENDER_EXTERNAL_URL_ENV
            raw = os.environ.get(RENDER_EXTERNAL_URL_ENV, "")
    if not raw.strip():
        return None
    origin = parse_origin(raw)
    if origin is None:
        raise SecurityConfigError(
            f"{env_name}: ожидается origin вида https://example.ru "
            "(только схема http/https, хост и порт; без пути, query и учётных данных)"
        )
    return origin


def load_security_settings() -> SecuritySettings:
    return SecuritySettings(
        public_origin=load_public_origin(),
        trusted_proxies=load_trusted_proxies(),
    )


def _parse_ip(value: str | None) -> _IpAddress | None:
    if not value:
        return None
    text = value.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _ip_is_trusted(ip: _IpAddress, trusted: Sequence[_IPNetwork]) -> bool:
    return any(ip.version == network.version and ip in network for network in trusted)


def is_trusted_proxy(host: str | None, trusted: Sequence[_IPNetwork]) -> bool:
    ip = _parse_ip(host)
    return ip is not None and _ip_is_trusted(ip, trusted)


def _split_header_values(values: Iterable[str]) -> list[str]:
    tokens: list[str] = []
    for value in values:
        tokens.extend(part.strip() for part in value.split(","))
    return [token for token in tokens if token]


def resolve_client_ip(
    peer: str | None, forwarded_for_values: Sequence[str],
    trusted: Sequence[_IPNetwork],
) -> str:
    """Return the client address without trusting arbitrary forwarded headers.

    * Untrusted or non-IP peer: forwarded headers are ignored completely.
    * Trusted peer: walk the X-Forwarded-For chain right-to-left, skip trusted
      proxies and return the first untrusted address. The leftmost entries are
      ignored, so a client cannot spoof its address by prepending values.
    * A malformed entry in the chain stops the walk at the last trusted hop.
    """
    peer_ip = _parse_ip(peer)
    if peer_ip is None:
        return (peer or "").strip()
    if not _ip_is_trusted(peer_ip, trusted):
        return str(peer_ip)
    tokens = _split_header_values(forwarded_for_values)
    if not tokens:
        return str(peer_ip)
    current = peer_ip
    for token in reversed(tokens):
        candidate = _parse_ip(token)
        if candidate is None:
            return str(current)
        if _ip_is_trusted(candidate, trusted):
            current = candidate
            continue
        return str(candidate)
    # Every hop is a trusted proxy; the client is the leftmost trusted hop.
    return str(current)


def _request_peer(request) -> str:
    return request.client.host if request.client else ""


def client_ip(request, trusted: Sequence[_IPNetwork]) -> str:
    return resolve_client_ip(
        _request_peer(request),
        request.headers.getlist("x-forwarded-for"),
        trusted,
    )


def expected_origin(
    request, public_origin: Origin | None, trusted: Sequence[_IPNetwork],
) -> Origin | None:
    """Origin this app expects for cookie-authenticated state changes.

    ``public_origin`` wins when configured. Otherwise the origin is derived
    from the request URL; forwarded headers are applied only from a trusted
    direct peer and only when all forwarded values agree. A malformed or
    conflicting forwarded value yields ``None`` (fail closed).
    """
    if public_origin is not None:
        return public_origin

    raw_url = str(request.url)
    try:
        parts = urlsplit(raw_url)
        original_port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS:
        return None
    host = _normalize_host(parts.hostname)
    if host is None:
        return None
    original_default = DEFAULT_PORTS[scheme]
    port = original_port if original_port is not None else original_default

    if not is_trusted_proxy(_request_peer(request), trusted):
        return scheme, host, port

    proto_tokens = [
        token.lower()
        for token in _split_header_values(
            request.headers.getlist("x-forwarded-proto")
        )
    ]
    if proto_tokens:
        if len(set(proto_tokens)) != 1 or proto_tokens[0] not in DEFAULT_PORTS:
            return None
        new_scheme = proto_tokens[0]
        if new_scheme != scheme:
            scheme = new_scheme
            if original_port is None or original_port == original_default:
                port = DEFAULT_PORTS[scheme]

    host_tokens = _split_header_values(
        request.headers.getlist("x-forwarded-host")
    )
    if host_tokens:
        parsed_hosts = [
            _parse_forwarded_authority(token, scheme) for token in host_tokens
        ]
        if any(item is None for item in parsed_hosts):
            return None
        if len(set(parsed_hosts)) != 1:
            return None
        host, port = parsed_hosts[0]  # type: ignore[misc]

    port_tokens = _split_header_values(
        request.headers.getlist("x-forwarded-port")
    )
    if port_tokens:
        if len(set(port_tokens)) != 1 or not port_tokens[0].isdigit():
            return None
        forwarded_port = int(port_tokens[0])
        if not 1 <= forwarded_port <= 65535:
            return None
        port = forwarded_port

    return scheme, host, port


def origin_matches(value: str | None, expected: Origin | None) -> bool:
    """Exact full-origin comparison (scheme, host and normalized port)."""
    if expected is None:
        return False
    return parse_origin(value) == expected


def referer_matches(value: str | None, expected: Origin | None) -> bool:
    """Compare the origin part of a Referer URL with the expected origin."""
    if expected is None or not isinstance(value, str):
        return False
    raw = value.strip()
    if not raw or raw.lower() == "null":
        return False
    try:
        parts = urlsplit(raw)
    except ValueError:
        return False
    if parts.username is not None or parts.password is not None:
        return False
    if not parts.scheme or not parts.netloc:
        return False
    return origin_matches(f"{parts.scheme}://{parts.netloc}", expected)
