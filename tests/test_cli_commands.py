"""One thin smoke test per command: does its cli.py wire arguments to the
right logic call, and does a destructive command actually gate on --yes.

These mock out bootstrap/connect and the logic module the command calls, so
they check wiring only. The logic itself is covered where it lives: `up` in
test_up.py, `rebuild` in test_rebuild.py, `down` in test_down.py, `self-update`
in test_self_update.py, `head-setup`/`head-yaml` in test_head.py.
"""

from typer.testing import CliRunner

from openstack_orchestrator.cli import app
from openstack_orchestrator.credential import cli as credential_cli
from openstack_orchestrator.facts import cli as facts_cli
from openstack_orchestrator.flavors import cli as flavors_cli
from openstack_orchestrator.rebuild import cli as rebuild_cli
from openstack_orchestrator.status import cli as status_cli
from openstack_orchestrator.up import cli as up_cli
from openstack_orchestrator.volume import cli as volume_cli

runner = CliRunner()

FACTS = {
    "name": "cp-head",
    "ip": "10.0.0.53",
    "network": "cp-net",
    "cidrs": ["10.0.0.0/24"],
    "security_groups": ["slurm-cluster"],
}
ENV = {"CLUSTER_NAME": "cp"}


def _no_bootstrap(monkeypatch, module):
    monkeypatch.setattr(module, "bootstrap", lambda: ("conn", FACTS, ENV))


def test_up_wires_flavor_and_options_through_to_scale_up(monkeypatch):
    calls = {}
    _no_bootstrap(monkeypatch, up_cli)
    monkeypatch.setattr(up_cli, "find_flavor", lambda conn, name: f"flavor:{name}")
    monkeypatch.setattr(up_cli, "show_sinfo", lambda: None)

    def fake_scale_up(conn, facts, cluster_name, nodes, flavor, **kw):
        calls.update(cluster_name=cluster_name, nodes=nodes, flavor=flavor, kw=kw)

    monkeypatch.setattr(up_cli, "scale_up", fake_scale_up)

    result = runner.invoke(app, ["up", "--nodes", "8", "--flavor", "m1.large"])

    assert result.exit_code == 0, result.output
    assert calls["cluster_name"] == "cp"
    assert calls["nodes"] == 8
    assert calls["flavor"] == "flavor:m1.large"


def test_rebuild_asks_to_confirm_and_only_then_replaces(monkeypatch):
    calls = {}
    _no_bootstrap(monkeypatch, rebuild_cli)
    monkeypatch.setattr(rebuild_cli, "resolve_targets", lambda conn, cn, specs: list(specs))
    monkeypatch.setattr(rebuild_cli, "target_flavors", lambda conn, targets: {})
    monkeypatch.setattr(rebuild_cli, "blocking_jobs", lambda targets: [])
    monkeypatch.setattr(rebuild_cli, "show_sinfo", lambda: None)
    monkeypatch.setattr(
        rebuild_cli,
        "replace_nodes",
        lambda conn, facts, cn, targets, flavors: calls.update(targets=targets),
    )

    # No --yes: refusing the typed confirmation must not touch replace_nodes.
    result = runner.invoke(app, ["rebuild", "cp-compute-3"], input="not-cp\n")
    assert result.exit_code == 1
    assert "confirmation did not match" in result.output
    assert calls == {}

    # --yes skips the prompt and reaches replace_nodes.
    result = runner.invoke(app, ["rebuild", "cp-compute-3", "--yes"])
    assert result.exit_code == 0, result.output
    assert calls["targets"] == ["cp-compute-3"]


def test_rebuild_with_live_jobs_refuses_without_force(monkeypatch):
    _no_bootstrap(monkeypatch, rebuild_cli)
    monkeypatch.setattr(rebuild_cli, "resolve_targets", lambda conn, cn, specs: list(specs))
    monkeypatch.setattr(rebuild_cli, "target_flavors", lambda conn, targets: {})
    monkeypatch.setattr(rebuild_cli, "blocking_jobs", lambda targets: ["123"])
    replaced = []
    monkeypatch.setattr(rebuild_cli, "replace_nodes", lambda *a: replaced.append(a))

    result = runner.invoke(app, ["rebuild", "cp-compute-3", "--yes"])

    assert result.exit_code == 1
    assert "still on these nodes" in result.output
    assert not replaced


def test_status_prints_head_facts_and_the_rows_from_node_rows(monkeypatch):
    _no_bootstrap(monkeypatch, status_cli)
    monkeypatch.setattr(status_cli, "show_sinfo", lambda: None)
    monkeypatch.setattr(
        status_cli,
        "node_rows",
        lambda conn, facts, cn: [("cp-compute-1", "idle", "10.0.0.5", "m1.large")],
    )

    result = runner.invoke(app, ["status"])

    assert result.exit_code == 0, result.output
    assert "cp-head" in result.output
    assert "cp-compute-1" in result.output


def test_flavors_lists_what_flavor_rows_returns(monkeypatch):
    monkeypatch.setattr(flavors_cli, "connect", lambda: "conn")
    monkeypatch.setattr(flavors_cli, "flavor_rows", lambda conn: [("m1.large", 16, 51200, 40)])

    result = runner.invoke(app, ["flavors"])

    assert result.exit_code == 0, result.output
    assert "m1.large" in result.output


def test_facts_prints_every_discovered_field(monkeypatch):
    monkeypatch.setattr(facts_cli, "connect", lambda: "conn")
    monkeypatch.setattr(
        facts_cli,
        "discover",
        lambda conn: {
            "id": "e21b48ef-0000",
            "name": "cp-head",
            "ip": "10.0.0.53",
            "network": "cp-net",
            "cidrs": ["10.0.0.0/24"],
        },
    )

    result = runner.invoke(app, ["facts"])

    assert result.exit_code == 0, result.output
    assert "CLUSTER_SELF_ID=e21b48ef-0000" in result.output
    assert "CLUSTER_HEAD_IP=10.0.0.53" in result.output


def test_volume_list_prints_the_rows_from_volume_rows(monkeypatch):
    monkeypatch.setattr(volume_cli, "connect", lambda: "conn")
    monkeypatch.setattr(
        volume_cli, "volume_rows", lambda conn: [("cp-data", 100, "available", "-")]
    )

    result = runner.invoke(app, ["volume", "list"])

    assert result.exit_code == 0, result.output
    assert "cp-data" in result.output
    assert "attachable" in result.output


def test_volume_create_derives_name_from_cluster_name(monkeypatch):
    calls = {}
    monkeypatch.setattr(volume_cli, "require_root", lambda: None)
    monkeypatch.setattr(volume_cli, "connect", lambda: "conn")
    monkeypatch.setattr(volume_cli, "load_env", lambda: ENV)
    monkeypatch.setattr(
        volume_cli, "create_volume", lambda conn, name, size: calls.update(name=name, size=size)
    )

    result = runner.invoke(app, ["volume", "create", "--size", "100"])

    assert result.exit_code == 0, result.output
    assert calls == {"name": "cp-data", "size": 100}


def test_volume_attach_wires_force_format_and_thread_count(monkeypatch):
    calls = {}
    _no_bootstrap(monkeypatch, volume_cli)
    monkeypatch.setattr(
        volume_cli,
        "attach_volume",
        lambda conn, facts, cn, name, force_format, nfsd_threads: calls.update(
            name=name, force_format=force_format, nfsd_threads=nfsd_threads
        ),
    )

    result = runner.invoke(
        app, ["volume", "attach", "cp-data", "--force-format", "--nfsd-threads", "16"]
    )

    assert result.exit_code == 0, result.output
    assert calls == {"name": "cp-data", "force_format": True, "nfsd_threads": 16}


def test_volume_detach_refuses_live_jobs_without_force(monkeypatch):
    _no_bootstrap(monkeypatch, volume_cli)
    monkeypatch.setattr(volume_cli, "running_jobs", lambda: 2)
    detached = []
    monkeypatch.setattr(volume_cli, "detach_volume", lambda *a: detached.append(a))

    result = runner.invoke(app, ["volume", "detach", "cp-data", "--yes"])

    assert result.exit_code == 1
    assert "SLURM job(s) are still running" in result.output
    assert not detached


def test_volume_detach_yes_skips_the_prompt(monkeypatch):
    calls = {}
    _no_bootstrap(monkeypatch, volume_cli)
    monkeypatch.setattr(volume_cli, "running_jobs", lambda: 0)
    monkeypatch.setattr(
        volume_cli, "detach_volume", lambda conn, facts, cn, name: calls.update(name=name)
    )

    result = runner.invoke(app, ["volume", "detach", "cp-data", "--yes"])

    assert result.exit_code == 0, result.output
    assert calls == {"name": "cp-data"}


def test_rotate_credential_reports_what_it_verified(monkeypatch):
    monkeypatch.setattr(credential_cli, "require_root", lambda: None)
    monkeypatch.setattr(
        credential_cli,
        "rotate_credential",
        lambda cred_id, cred_secret: ("svc", "proj", ["member"]),
    )

    result = runner.invoke(
        app, ["rotate-credential", "--cred-id", "abc", "--cred-secret", "s3cr3t"]
    )

    assert result.exit_code == 0, result.output
    assert "svc" in result.output and "proj" in result.output
    assert "cluster.env updated" in result.output
