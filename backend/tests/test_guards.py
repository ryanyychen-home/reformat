from types import SimpleNamespace

import pytest
from starlette.requests import Request

from reformat.api.guards import client_ip


@pytest.mark.parametrize(
    "peer,networks,header,expected",
    [
        ("10.42.0.8", "", "203.0.113.9", "10.42.0.8"),
        ("192.0.2.8", "10.42.0.0/16", "203.0.113.9", "192.0.2.8"),
        ("10.42.0.8", "10.42.0.0/16", "203.0.113.9", "203.0.113.9"),
        ("10.42.0.8", "10.42.0.0/16", "2001:db8::1", "2001:db8::1"),
        ("10.42.0.8", "10.42.0.0/16", "bad, 203.0.113.9", "10.42.0.8"),
    ],
)
def test_only_trusted_ingress_can_supply_client_ip(peer, networks, header, expected):
    app = SimpleNamespace(
        state=SimpleNamespace(
            settings=SimpleNamespace(
                trusted_proxy_networks=networks,
            )
        )
    )
    request = Request(
        {
            "type": "http",
            "client": (peer, 12345),
            "app": app,
            "headers": [(b"cf-connecting-ip", header.encode())],
        }
    )
    assert client_ip(request) == expected
