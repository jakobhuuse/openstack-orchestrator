"""utils/remote.py: SSH to compute nodes, and the keys that make it work."""

from openstack_orchestrator.errors import ClusterError
from openstack_orchestrator.utils import remote


def test_bare_pubkey_reduces_a_line_to_type_and_base64():
    line = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBg8v9x comment ignored"
    assert remote.bare_pubkey(line) == "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBg8v9x"


def test_bare_pubkey_accepts_every_supported_key_type():
    for keytype in ("ssh-rsa", "ssh-dss", "ssh-ed25519", "ecdsa-sha2-nistp256"):
        line = f"{keytype} AAAABBBB=="
        assert remote.bare_pubkey(line) == f"{keytype} AAAABBBB=="


def test_bare_pubkey_is_none_for_a_line_with_no_key():
    assert remote.bare_pubkey("# just a comment") is None
    assert remote.bare_pubkey("") is None
    assert remote.bare_pubkey("not-a-key-type AAAA1234") is None


def test_head_pubkey_reads_the_pub_file(tmp_path, monkeypatch):
    key = tmp_path / "id_ed25519"
    key.with_suffix(".pub").write_text("ssh-ed25519 AAAAKEY head@cluster\n")
    monkeypatch.setattr(remote, "HEAD_KEY", key)

    assert remote.head_pubkey() == "ssh-ed25519 AAAAKEY head@cluster"


def test_head_pubkey_raises_a_helpful_error_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(remote, "HEAD_KEY", tmp_path / "id_ed25519")

    try:
        remote.head_pubkey()
        raise AssertionError("expected ClusterError")
    except ClusterError as e:
        assert "head-setup.sh" in str(e)


def test_wait_for_ssh_returns_true_as_soon_as_ssh_succeeds(monkeypatch):
    calls = []

    def fake_ssh(ip, cmd, timeout=30):
        calls.append(ip)
        returncode = 0 if len(calls) >= 2 else 1
        return type("R", (), {"returncode": returncode})()

    monkeypatch.setattr(remote, "ssh", fake_ssh)
    monkeypatch.setattr(remote.time, "sleep", lambda _s: None)

    assert remote.wait_for_ssh("10.0.0.5", deadline=remote.time.time() + 60) is True
    assert len(calls) == 2


def test_wait_for_ssh_gives_up_after_the_deadline(monkeypatch):
    monkeypatch.setattr(
        remote, "ssh", lambda ip, cmd, timeout=30: type("R", (), {"returncode": 1})()
    )
    monkeypatch.setattr(remote.time, "sleep", lambda _s: None)

    assert remote.wait_for_ssh("10.0.0.5", deadline=remote.time.time() - 1) is False
