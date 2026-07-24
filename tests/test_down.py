"""`cluster down` has to undo everything `cluster up` wrote, not just the instances."""

import pytest
from typer.testing import CliRunner

from openstack_orchestrator.cli import app
from openstack_orchestrator.down import cli as down_cli
from openstack_orchestrator.down import teardown

FACTS = {"name": "cp-head", "ip": "10.0.0.53"}


@pytest.fixture
def slurm_files(tmp_path, monkeypatch):
    """Stand in for the generated config, so nothing touches the real /etc."""
    slurm_conf = tmp_path / "slurm.conf"
    cgroup_conf = tmp_path / "cgroup.conf"
    slurm_conf.write_text("NodeName=cp-compute-[1-8] CPUs=16 RealMemory=50189\n")
    cgroup_conf.write_text("CgroupPlugin=cgroup/v2\n")
    monkeypatch.setattr(teardown, "SLURM_CONF", slurm_conf)
    monkeypatch.setattr(teardown, "CGROUP_CONF", cgroup_conf)
    return slurm_conf, cgroup_conf


@pytest.fixture
def recorder(monkeypatch):
    """Capture the side effects instead of performing them."""
    calls = {"hosts": None, "stopped": False}
    monkeypatch.setattr(teardown, "write_hosts_block", lambda e: calls.__setitem__("hosts", e))
    monkeypatch.setattr(teardown, "stop_slurmctld", lambda: calls.__setitem__("stopped", True))
    return calls


def test_generated_slurm_config_is_removed(slurm_files, recorder):
    """The bug: deleting the instances left slurm.conf naming them, so sinfo
    went on reporting nodes that no longer existed."""
    slurm_conf, cgroup_conf = slurm_files
    teardown.forget_slurm_nodes(FACTS)
    assert not slurm_conf.exists()
    assert not cgroup_conf.exists()


def test_slurmctld_is_stopped(slurm_files, recorder):
    teardown.forget_slurm_nodes(FACTS)
    assert recorder["stopped"]


def test_head_keeps_its_own_hosts_entry(slurm_files, recorder):
    """Everything else goes, but the head still has to resolve itself."""
    teardown.forget_slurm_nodes(FACTS)
    assert recorder["hosts"] == [("cp-head", "10.0.0.53")]


def test_forget_is_idempotent(slurm_files, recorder):
    """Running `down` twice, or after a partial failure, must not error."""
    teardown.forget_slurm_nodes(FACTS)
    teardown.forget_slurm_nodes(FACTS)


class FakeCompute:
    def __init__(self):
        self.deleted = []

    def delete_server(self, server_id):
        self.deleted.append(server_id)


class FakeConn:
    def __init__(self):
        self.compute = FakeCompute()


class FakeServer:
    def __init__(self, name):
        self.name = name
        self.id = f"id-{name}"


def test_delete_nodes_also_forgets_them(slurm_files, recorder, monkeypatch):
    """Deleting instances and forgetting them has to be one step: a `down` that
    did only the first is the bug this covers."""
    slurm_conf, _ = slurm_files
    monkeypatch.setattr(teardown, "data_device", lambda: None)
    conn = FakeConn()
    teardown.delete_nodes(conn, FACTS, [FakeServer("cp-compute-1"), FakeServer("cp-compute-2")])
    assert conn.compute.deleted == ["id-cp-compute-1", "id-cp-compute-2"]
    assert not slurm_conf.exists()
    assert recorder["stopped"]


def test_export_is_cleared_when_data_is_mounted(slurm_files, recorder, monkeypatch):
    """Addresses left in the export outlive the nodes and can be reissued."""
    exported = []
    monkeypatch.setattr(teardown, "data_device", lambda: "/dev/vdb")
    monkeypatch.setattr(teardown, "write_exports", exported.append)
    teardown.delete_nodes(FakeConn(), FACTS, [FakeServer("cp-compute-1")])
    assert exported == [[]]


runner = CliRunner()


def test_down_cli_confirms_before_deleting(monkeypatch):
    """The wiring in down/cli.py, not teardown.py: does `cluster down` actually
    ask before it deletes, and only call delete_nodes once it is answered."""
    deleted = []
    monkeypatch.setattr(down_cli, "bootstrap", lambda: ("conn", FACTS, {"CLUSTER_NAME": "cp"}))
    monkeypatch.setattr(down_cli, "deletable_nodes", lambda conn, cn: [FakeServer("cp-compute-1")])
    monkeypatch.setattr(down_cli, "delete_nodes", lambda conn, facts, nodes: deleted.append(nodes))
    monkeypatch.setattr(down_cli, "show_sinfo", lambda: None)

    result = runner.invoke(app, ["down"], input="not-cp\n")
    assert result.exit_code == 1
    assert not deleted

    result = runner.invoke(app, ["down"], input="cp\n")
    assert result.exit_code == 0, result.output
    assert len(deleted) == 1 and deleted[0][0].name == "cp-compute-1"


def test_down_cli_yes_skips_the_prompt(monkeypatch):
    deleted = []
    monkeypatch.setattr(down_cli, "bootstrap", lambda: ("conn", FACTS, {"CLUSTER_NAME": "cp"}))
    monkeypatch.setattr(down_cli, "deletable_nodes", lambda conn, cn: [FakeServer("cp-compute-1")])
    monkeypatch.setattr(down_cli, "delete_nodes", lambda conn, facts, nodes: deleted.append(nodes))
    monkeypatch.setattr(down_cli, "show_sinfo", lambda: None)

    result = runner.invoke(app, ["down", "--yes"])

    assert result.exit_code == 0, result.output
    assert len(deleted) == 1


def test_down_cli_with_no_nodes_does_not_call_delete(monkeypatch):
    deleted = []
    monkeypatch.setattr(down_cli, "bootstrap", lambda: ("conn", FACTS, {"CLUSTER_NAME": "cp"}))
    monkeypatch.setattr(down_cli, "deletable_nodes", lambda conn, cn: [])
    monkeypatch.setattr(down_cli, "delete_nodes", lambda *a: deleted.append(a))
    monkeypatch.setattr(down_cli, "show_sinfo", lambda: None)

    result = runner.invoke(app, ["down", "--yes"])

    assert result.exit_code == 0, result.output
    assert "no compute nodes tagged" in result.output
    assert not deleted
