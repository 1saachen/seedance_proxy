"""Network restrictions for customer business keys."""
from functools import lru_cache
from ipaddress import IPv6Address, IPv6Network, ip_address, ip_network
import json


MAX_ENTRIES = 256


def _network(value: str):
    value = value.strip()
    if not value or "%" in value:
        raise ValueError("invalid address")
    _, slash, prefix = value.partition("/")
    if slash and not (prefix.isascii() and prefix.isdecimal()):
        raise ValueError("use a prefix length for CIDR")
    network = ip_network(value, strict=True)
    if isinstance(network, IPv6Network) and network.prefixlen >= 96:
        mapped = network.network_address.ipv4_mapped
        if mapped is not None:
            return ip_network((mapped, network.prefixlen - 96))
    return network


def canonical(entries: list[str]) -> list[str]:
    values = []
    for entry in entries:
        network = _network(entry)
        values.append(str(network.network_address) if network.prefixlen == network.max_prefixlen else str(network))
    return list(dict.fromkeys(values))


@lru_cache(maxsize=256)
def _networks(stored: str):
    values = json.loads(stored)
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise ValueError("invalid stored allowlist")
    return tuple(_network(value) for value in values)


def permits(stored: str | None, peer: str | None) -> bool:
    if stored is None:
        return True
    if not peer or "%" in peer:
        return False
    try:
        address = ip_address(peer)
        if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        return any(address in network for network in _networks(stored))
    except (ValueError, TypeError):
        return False
