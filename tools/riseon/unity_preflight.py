"""Resolve required Editor hosts without reading or changing network settings."""
import ipaddress
import json
import subprocess
import sys

HOSTS = ("cdp.cloud.unity3d.com",)


def validate_addresses(host, addresses):
    values = sorted(set(addresses))
    if not values:
        raise ValueError(f"Unity DNS preflight failed: {host} resolved to no addresses. Change DNS to a resolver that serves Unity hosts, then run again.")
    for value in values:
        address = ipaddress.ip_address(value)
        address = address.ipv4_mapped or address if isinstance(address, ipaddress.IPv6Address) else address
        if address.is_loopback or address.is_unspecified:
            raise ValueError(f"Unity DNS preflight failed: {host} resolves to sinkhole {value}. Change DNS to a resolver that serves Unity hosts, then run again. No retry or network setting change was performed.")
    return values


def _resolve(host):
    # A child owns the blocking OS resolver so timeout leaves no resolver thread.
    try:
        result = subprocess.run([sys.executable, "-B", "-c",
            "import json,socket,sys; print(json.dumps(sorted({x[4][0] for x in socket.getaddrinfo(sys.argv[1],443)})))", host],
            capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f"Unity DNS preflight failed: {host} resolver {type(error).__name__}. Change DNS to a resolver that serves Unity hosts, then run again.") from error
    if result.returncode:
        raise ValueError(f"Unity DNS preflight failed: {host} could not resolve. Change DNS to a resolver that serves Unity hosts, then run again.")
    return json.loads(result.stdout)


def check_dns(resolver=None):
    resolver = resolver or _resolve
    return {host: validate_addresses(host, resolver(host)) for host in HOSTS}
