"""SSRF protection for outbound webhooks: only public addresses, https in production."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


class UnsafeURL(ValueError):
    pass


def validate_webhook_url(url: str, *, production: bool) -> str:
    u = urlparse(url)
    if u.scheme not in ("https", "http") or not u.hostname:
        raise UnsafeURL("url must be http(s) with a host")
    if production and u.scheme != "https":
        raise UnsafeURL("https is required")
    if u.username or u.password:
        raise UnsafeURL("credentials in url are not allowed")
    if production:
        assert_public_host(u.hostname, u.port or 443)
    return url


def assert_public_host(host: str, port: int) -> None:
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise UnsafeURL("host does not resolve") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise UnsafeURL("host resolves to a non-public address")
