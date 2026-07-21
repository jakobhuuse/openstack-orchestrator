import pytest

from openstack_orchestrator.utils import git
from openstack_orchestrator.utils.errors import ClusterError


def _fake_run(returncode=0, stdout="", stderr=""):
    return lambda *a, **k: type(
        "R", (), {"returncode": returncode, "stdout": stdout, "stderr": stderr}
    )()


def test_git_env_points_at_the_deploy_key_when_present(tmp_path, monkeypatch):
    key = tmp_path / "deploy_key"
    key.write_text("private")
    monkeypatch.setattr(git, "DEPLOY_KEY", key)
    ssh = git.git_env()["GIT_SSH_COMMAND"]
    assert str(key) in ssh
    assert "IdentitiesOnly=yes" in ssh


def test_git_env_has_no_ssh_command_without_a_deploy_key(tmp_path, monkeypatch):
    """On a laptop with no head deploy key, git falls back to ambient SSH."""
    monkeypatch.setattr(git, "DEPLOY_KEY", tmp_path / "absent")
    assert "GIT_SSH_COMMAND" not in git.git_env()


def test_parse_latest_tag_orders_by_semver():
    out = (
        "aaa\trefs/tags/v1.2.0\n"
        "bbb\trefs/tags/v1.10.0\n"
        "bbb\trefs/tags/v1.10.0^{}\n"  # an annotated tag shows a dereferenced line too
        "ccc\trefs/tags/v1.9.0\n"
    )
    assert git.parse_latest_tag(out) == "v1.10.0"


def test_parse_latest_tag_ignores_prereleases_and_non_tags():
    out = (
        "aaa\trefs/tags/v2.0.0-rc1\n"
        "bbb\trefs/tags/nightly\n"
        "ccc\trefs/tags/v1.0.0\n"
        "ddd\trefs/heads/main\n"
    )
    assert git.parse_latest_tag(out) == "v1.0.0"


def test_parse_latest_tag_none_without_release_tags():
    assert git.parse_latest_tag("aaa\trefs/tags/nightly\n") is None


def test_latest_tag_errors_when_the_repo_has_no_releases(monkeypatch):
    monkeypatch.setattr(git, "git_env", dict)
    monkeypatch.setattr(git, "run", _fake_run(stdout="x\trefs/heads/main\n"))
    with pytest.raises(ClusterError):
        git.latest_tag()


def test_latest_tag_errors_when_ls_remote_fails(monkeypatch):
    monkeypatch.setattr(git, "git_env", dict)
    monkeypatch.setattr(git, "run", _fake_run(returncode=128, stderr="Permission denied"))
    with pytest.raises(ClusterError):
        git.latest_tag()
