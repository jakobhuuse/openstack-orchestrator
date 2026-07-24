"""utils/userdata.py: the cloud-config a compute node boots from."""

import base64

from openstack_orchestrator.utils import userdata

FACTS = {"ip": "10.0.0.53", "name": "cp-head"}


def test_compute_user_data_embeds_the_munge_key_as_base64(tmp_path, monkeypatch):
    munge_key = tmp_path / "munge.key"
    munge_key.write_bytes(b"secret-bytes")
    monkeypatch.setattr(userdata, "MUNGE_KEY", munge_key)
    monkeypatch.setattr(userdata, "head_pubkey", lambda: "ssh-ed25519 HEADKEY")
    monkeypatch.setattr(userdata, "operator_pubkeys", lambda: [])

    out = userdata.compute_user_data(FACTS, "cp-compute-1")

    assert base64.b64encode(b"secret-bytes").decode() in out


def test_compute_user_data_lists_head_and_operator_keys_without_duplicates(monkeypatch):
    monkeypatch.setattr(userdata, "MUNGE_KEY", type("P", (), {"read_bytes": lambda self: b"x"})())
    monkeypatch.setattr(userdata, "head_pubkey", lambda: "ssh-ed25519 HEADKEY")
    monkeypatch.setattr(
        userdata, "operator_pubkeys", lambda: ["ssh-ed25519 OPKEY", "ssh-ed25519 HEADKEY"]
    )

    out = userdata.compute_user_data(FACTS, "cp-compute-1")

    assert out.count("ssh-ed25519 HEADKEY") == 1
    assert "ssh-ed25519 OPKEY" in out


def test_compute_user_data_sets_the_hostname_and_conf_server(monkeypatch):
    monkeypatch.setattr(userdata, "MUNGE_KEY", type("P", (), {"read_bytes": lambda self: b"x"})())
    monkeypatch.setattr(userdata, "head_pubkey", lambda: "ssh-ed25519 HEADKEY")
    monkeypatch.setattr(userdata, "operator_pubkeys", lambda: [])

    out = userdata.compute_user_data(FACTS, "cp-compute-3")

    assert "hostname: cp-compute-3" in out
    assert "--conf-server 10.0.0.53" in out
    assert "10.0.0.53 cp-head" in out
