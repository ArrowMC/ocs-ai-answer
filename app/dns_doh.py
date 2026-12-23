import ipaddress
import json
import logging
import socket
import threading
import time
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

_DEFAULT_DOH_URLS = (
    "https://223.5.5.5/resolve",
    "https://1.12.12.12/resolve",
)

_orig_getaddrinfo = socket.getaddrinfo
_installed = False
_lock = threading.Lock()
# host (lowercase) -> (ips, expire_monotonic)
_cache: dict[str, tuple[list[str], float]] = {}
_os_dns_failed = False


def _is_ip_or_local(host: str | bytes | None) -> bool:
    if not host:
        return True
    if isinstance(host, bytes):
        try:
            host = host.decode("ascii")
        except Exception:
            return True
    h = host.strip().lower()
    if not h or h == "localhost" or "." not in h:
        return True
    try:
        ipaddress.ip_address(h.strip("[]"))
        return True
    except ValueError:
        return False


def _query_doh(host: str, doh_urls: tuple[str, ...] = _DEFAULT_DOH_URLS) -> tuple[list[str], int]:
    """Resolve IPv4 A records via IP-addressed DoH endpoints (no OS DNS required)."""
    encoded = urllib.parse.quote(host, safe="")
    for base in doh_urls:
        url = f"{base}?name={encoded}&type=A"
        try:
            req = urllib.request.Request(
                url,
                headers={"Accept": "application/dns-json", "User-Agent": "ocs-ai-answer/2.0"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            answers = data.get("Answer") or []
            ips: list[str] = []
            ttls: list[int] = []
            for ans in answers:
                if ans.get("type") == 1 and ans.get("data"):
                    ip_str = str(ans["data"]).strip()
                    try:
                        ipaddress.IPv4Address(ip_str)
                        ips.append(ip_str)
                        if isinstance(ans.get("TTL"), (int, float)):
                            ttls.append(int(ans["TTL"]))
                    except ValueError:
                        continue
            if ips:
                ttl = max(60, min(600, min(ttls) if ttls else 300))
                logger.info("DoH resolved %s -> %s (via %s, ttl=%ds)", host, ips, base, ttl)
                return ips, ttl
        except Exception as e:
            logger.debug("DoH query failed for %s via %s: %s", host, base, e)
    return [], 0


def _build_addrinfo(
    ips: list[str],
    port: int | str | None,
    family: int,
    socktype: int,
    proto: int,
    flags: int,
):
    results = []
    # Respect family filter; DoH returns IPv4
    if family not in (0, socket.AF_UNSPEC, socket.AF_INET):
        return results
    for ip in ips:
        results.extend(
            _orig_getaddrinfo(ip, port, socket.AF_INET, socktype, proto, flags)
        )
    return results


def _resolve_with_doh(host_str: str) -> list[str]:
    now = time.monotonic()
    with _lock:
        entry = _cache.get(host_str)
        if entry and entry[1] > now:
            return entry[0]

    ips, ttl = _query_doh(host_str)
    if ips:
        with _lock:
            _cache[host_str] = (ips, time.monotonic() + ttl)
    return ips


def _doh_getaddrinfo(
    host,
    port,
    family=0,
    type=0,
    proto=0,
    flags=0,
):
    global _os_dns_failed

    if _is_ip_or_local(host):
        return _orig_getaddrinfo(host, port, family, type, proto, flags)

    host_str = host.decode("ascii") if isinstance(host, bytes) else str(host)
    host_key = host_str.strip().lower()

    # Fast path: valid DoH cache hit
    now = time.monotonic()
    with _lock:
        entry = _cache.get(host_key)
        cached_ips = entry[0] if (entry and entry[1] > now) else None
        os_broken = _os_dns_failed

    if cached_ips:
        res = _build_addrinfo(cached_ips, port, family, type, proto, flags)
        if res:
            return res

    # If OS DNS already failed once in this process, go directly to DoH to avoid 10s+ timeouts
    if os_broken:
        ips = _resolve_with_doh(host_key)
        if ips:
            res = _build_addrinfo(ips, port, family, type, proto, flags)
            if res:
                return res

    # Standard OS DNS attempt
    try:
        return _orig_getaddrinfo(host, port, family, type, proto, flags)
    except socket.gaierror:
        logger.warning(
            "OS DNS resolution failed for '%s', falling back to DoH (AliDNS/DNSPod)",
            host_key,
        )
        with _lock:
            _os_dns_failed = True
        ips = _resolve_with_doh(host_key)
        if ips:
            res = _build_addrinfo(ips, port, family, type, proto, flags)
            if res:
                return res
        raise


def install_doh_fallback() -> None:
    """Install process-wide DoH fallback for socket.getaddrinfo (idempotent)."""
    global _installed
    if _installed:
        return
    socket.getaddrinfo = _doh_getaddrinfo
    _installed = True
    logger.info("DNS-over-HTTPS (DoH) fallback enabled (AliDNS / DNSPod)")
