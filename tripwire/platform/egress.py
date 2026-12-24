"""Outgoing requests to an address someone typed into the settings.

The address must be https on a public host. The name is resolved once, every address it resolves to has to
be public, and the connection goes to exactly the address that was checked, so a name that changes its
answer between the check and the call gains nothing. Redirects are not followed."""
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit


class Blocked(ValueError):
    pass


def public(ip: str) -> bool:
    a = ipaddress.ip_address(ip.split("%")[0])
    a = getattr(a, "ipv4_mapped", None) or a
    # is_global is False for private, loopback, link-local, carrier-grade NAT and documentation ranges
    return a.is_global and not a.is_multicast and not (a.version == 6 and (a.sixtofour or a.teredo or a in ipaddress.ip_network("64:ff9b::/96")))


def check(url: str) -> tuple:
    """(host, port, path). Raises Blocked with the reason. Doesn't touch the network."""
    try:
        u = urlsplit(str(url))
        host, port = u.hostname, u.port or 443
    except ValueError:
        raise Blocked("The address can't be read.")
    if u.scheme != "https" or not host:
        raise Blocked("The address must start with https://.")
    if u.username or u.password:
        raise Blocked("The address can't contain a user name or password.")
    if port not in (443, 8443):
        raise Blocked("The address must use port 443 or 8443.")
    if any(ord(c) < 33 for c in str(url)):
        raise Blocked("The address contains a space or control character.")
    try:
        ok = public(host)
    except ValueError:
        ok = "." in host and not host.endswith((".localhost", ".local", ".internal")) and not host.replace(".", "").isdigit()
    if not ok:
        raise Blocked("The address must be a public host.")
    return host, port, (u.path or "/") + (f"?{u.query}" if u.query else "")


def resolve(host: str, port: int) -> str:
    ips = sorted({r[4][0] for r in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})
    if not ips or not all(public(ip) for ip in ips):
        raise Blocked(f"{host} points to an address that isn't public.")
    return ips[0]


class _Pinned(http.client.HTTPSConnection):
    def __init__(self, ip, host, port, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        self.sock = self._context.wrap_socket(socket.create_connection((self._ip, self.port), self.timeout), server_hostname=self.host)


def post(url: str, body: bytes, headers: dict, timeout: float = 10, resolver=resolve, conn=_Pinned) -> int:
    host, port, path = check(url)
    c = conn(resolver(host, port), host, port, timeout)
    try:
        c.request("POST", path, body=body, headers={"Content-Type": "application/json", **headers})
        status = c.getresponse().status
    finally:
        c.close()
    if not 200 <= status < 300:      # a redirect counts as a failure: following it could lead anywhere
        raise ConnectionError(f"{host} answered {status}")
    return status
