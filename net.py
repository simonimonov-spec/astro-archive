"""On which networks of this computer an archive can be shared. A public address is never offered."""
from __future__ import annotations
import ipaddress, socket

TAILSCALE = ipaddress.ip_network('100.64.0.0/10')  # the range Tailscale gives its computers
HERE = '127.0.0.1'
NAMES = dict(tailscale='Tailscale', home='Домашна мрежа', here='Само този компютър')


def kind(address):
    ip = ipaddress.ip_address(address)
    if ip.is_loopback:
        return 'here'
    if ip in TAILSCALE:
        return 'tailscale'
    return 'home' if ip.is_private and not ip.is_link_local else ''


def networks():
    """[(kind, address)], the tunnel first."""
    try:
        found = {row[4][0] for row in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        found = set()
    order = list(NAMES)
    return sorted(((kind(ip), ip) for ip in found | {HERE} if kind(ip)), key=lambda n: (order.index(n[0]), n[1]))


def address(via):
    """The address to listen on for a saved choice "kind ip", or None when that network is off now. The home router
    may give another address the next day, so the only network of the same kind is taken instead."""
    wanted, _, ip = via.partition(' ')
    same = [a for k, a in networks() if k == wanted]
    return ip if ip in same else same[0] if len(same) == 1 else None
