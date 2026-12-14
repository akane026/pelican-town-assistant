"""Connect to a validated public address while verifying TLS for its hostname."""

import http.client
import ipaddress
import socket
import ssl
from contextlib import contextmanager

import certifi


class NonPublicAddress(ValueError):
    pass


@contextmanager
def public_https_connection(host, timeout):
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(row[4][0]) for row in addresses]
    if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
        raise NonPublicAddress()

    context = ssl.create_default_context(cafile=certifi.where())
    with http.client.HTTPSConnection(host, timeout=timeout) as connection:
        raw = socket.create_connection((str(ips[0]), 443), timeout=timeout)
        try:
            connection.sock = context.wrap_socket(raw, server_hostname=host)
        except Exception:
            raw.close()
            raise
        yield connection
