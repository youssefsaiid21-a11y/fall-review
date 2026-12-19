"""Check callback routing without using any real credentials or network access."""

import pytest

from deploy.upload import public_host


def test_redeploy_keeps_host_for_the_right_server_only(tmp_path):
    ip = "192.0.2.123"
    host = "static.123.2.0.192.clients.your-server.de"
    assert public_host(ip, tmp_path) == ip
    (tmp_path / "hetzner-ip").write_text(ip)
    (tmp_path / "hetzner-host").write_text(host + "\n")
    assert public_host(ip, tmp_path) == host
    assert public_host("192.0.2.124", tmp_path) == "192.0.2.124"
    (tmp_path / "hetzner-host").write_text("unexpected.example.org")
    with pytest.raises(ValueError):
        public_host(ip, tmp_path)
