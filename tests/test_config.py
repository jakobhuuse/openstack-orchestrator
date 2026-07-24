"""config.py: reading cluster.env, and the errors that mean this is not a real head."""

import pytest

from openstack_orchestrator import config
from openstack_orchestrator.errors import ClusterError


def test_load_env_raises_when_the_file_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "cluster.env")

    with pytest.raises(ClusterError) as excinfo:
        config.load_env()
    assert "not found" in str(excinfo.value)
    assert "head.yaml" in str(excinfo.value)


def test_load_env_raises_a_distinct_error_for_a_permission_problem(tmp_path, monkeypatch):
    env_file = tmp_path / "cluster.env"
    env_file.write_text("CLUSTER_NAME=cp\n")
    env_file.chmod(0o000)
    monkeypatch.setattr(config, "ENV_FILE", env_file)

    try:
        with pytest.raises(ClusterError) as excinfo:
            config.load_env()
        assert "sudo" in str(excinfo.value)
    finally:
        env_file.chmod(0o600)  # tmp_path cleanup needs to read it back


def test_load_env_parses_key_value_pairs_and_strips_quotes(tmp_path, monkeypatch):
    env_file = tmp_path / "cluster.env"
    env_file.write_text(
        "# a comment\n"
        "\n"
        "CLUSTER_NAME=cp\n"
        'OS_AUTH_URL="https://keystone.example:5000"\n'
        "OS_REGION_NAME='RegionOne'\n"
        "not-a-valid-line-without-equals\n"
    )
    monkeypatch.setattr(config, "ENV_FILE", env_file)

    env = config.load_env()

    assert env["CLUSTER_NAME"] == "cp"
    assert env["OS_AUTH_URL"] == "https://keystone.example:5000"
    assert env["OS_REGION_NAME"] == "RegionOne"


def test_cluster_name_defaults_when_unset():
    assert config.cluster_name({}) == config.DEFAULT_CLUSTER_NAME


def test_cluster_name_reads_the_env_value():
    assert config.cluster_name({"CLUSTER_NAME": "hpc"}) == "hpc"


def test_set_env_values_wraps_an_os_error(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "missing-dir" / "cluster.env")

    with pytest.raises(ClusterError) as excinfo:
        config.set_env_values({"CLUSTER_NAME": "cp"})
    assert "could not" in str(excinfo.value)
