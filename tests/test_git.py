import pytest

from openstack_orchestrator.utils import git
from openstack_orchestrator.utils.errors import ClusterError


def _fake_run(returncode=0, stdout="", stderr=""):
    return lambda *a, **k: type(
        "R", (), {"returncode": returncode, "stdout": stdout, "stderr": stderr}
    )()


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
    monkeypatch.setattr(git, "run", _fake_run(stdout="x\trefs/heads/main\n"))
    with pytest.raises(ClusterError):
        git.latest_tag()


def test_latest_tag_errors_when_ls_remote_fails(monkeypatch):
    monkeypatch.setattr(git, "run", _fake_run(returncode=128, stderr="Permission denied"))
    with pytest.raises(ClusterError):
        git.latest_tag()
