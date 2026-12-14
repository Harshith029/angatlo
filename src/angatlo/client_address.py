"""Her network address behind Render's proxies, for the web chat's limits (ADR 0005).

Render does not document a header for it. Its proxy keeps a visitor's own X-Forwarded-For and adds the address it
saw to the end (reported on Render's community forum, not in its docs), and Render sits behind Cloudflare, so more
proxies may add theirs. So only the end of the chain can be believed: walk it from the right, skip every address of
a proxy we know (Cloudflare's published ranges, and any address that is not public), and her address is the first
one left. Whatever a visitor writes stands to the left of the ones the proxies add, so it is never reached.
"""
from __future__ import annotations

import ipaddress

# Cloudflare's published ranges (https://www.cloudflare.com/ips/), which change rarely.
CLOUDFLARE = tuple(ipaddress.ip_network(block) for block in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18", "108.162.192.0/18",
    "190.93.240.0/20", "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
    "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32", "2405:8100::/32", "2a06:98c0::/29",
    "2c0f:f248::/32"))


def _proxy(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return not address.is_global or any(address in block for block in CLOUDFLARE)


def forwarded_client(forwarded_for: str, peer: str) -> str:
    """Her address from the X-Forwarded-For chain (all its header lines joined with commas) and the connection's own
    address `peer`. The last entry that is not a known proxy; `peer` when every entry is one, or there is none. An
    entry that is not an address is returned as it is, for the caller to refuse: an address the proxies added is
    never malformed, and the entries to its left must not be reached to find a better one."""
    for entry in reversed([part.strip() for part in forwarded_for.split(",") if part.strip()]):
        try:
            address = ipaddress.ip_address(entry)
        except ValueError:
            return entry
        if not _proxy(address):
            return entry
    return peer
