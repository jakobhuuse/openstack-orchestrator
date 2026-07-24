import pytest

from openstack_orchestrator.credential import rotate
from openstack_orchestrator.errors import ClusterError


def test_rotate_credential_refuses_without_an_auth_url(monkeypatch):
    """OS_AUTH_URL missing means this is not a real head's cluster.env, and
    verifying against no URL at all would just be a confusing failure."""
    monkeypatch.setattr(rotate, "load_env", lambda: {})

    with pytest.raises(ClusterError) as excinfo:
        rotate.rotate_credential("new-id", "new-secret")
    assert "OS_AUTH_URL" in str(excinfo.value)


def test_rotate_credential_verifies_before_writing_anything(monkeypatch):
    """A typo'd or under-scoped credential must be caught before cluster.env
    is touched, not after."""
    monkeypatch.setattr(
        rotate, "load_env", lambda: {"OS_AUTH_URL": "https://keystone.example:5000"}
    )
    seen = {}

    def fake_verify(auth_url, cred_id, cred_secret):
        seen["verify"] = (auth_url, cred_id, cred_secret)
        raise ClusterError("did not authenticate")

    monkeypatch.setattr(rotate, "verify", fake_verify)
    written = []
    monkeypatch.setattr(rotate, "set_env_values", lambda values: written.append(values))

    with pytest.raises(ClusterError):
        rotate.rotate_credential("new-id", "new-secret")

    assert seen["verify"] == ("https://keystone.example:5000", "new-id", "new-secret")
    assert not written


def test_rotate_credential_writes_both_keys_and_returns_verify_result(monkeypatch):
    monkeypatch.setattr(
        rotate, "load_env", lambda: {"OS_AUTH_URL": "https://keystone.example:5000"}
    )
    monkeypatch.setattr(rotate, "verify", lambda *a: ("svc", "proj", ["member"]))
    written = []
    monkeypatch.setattr(rotate, "set_env_values", lambda values: written.append(values))

    result = rotate.rotate_credential("new-id", "new-secret")

    assert result == ("svc", "proj", ["member"])
    assert written == [{"OS_APP_CRED_ID": "new-id", "OS_APP_CRED_SECRET": "new-secret"}]
