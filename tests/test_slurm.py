"""utils/slurm.py: everything is a no-op before slurm.conf exists, and
subprocess failures are reported rather than mistaken for a clean result."""

from pathlib import Path

from openstack_orchestrator.utils import slurm


def _fake_run(recorder, returncode=0, stdout="", stderr=""):
    def run(cmd, **kw):
        recorder.append(cmd)
        return type("R", (), {"returncode": returncode, "stdout": stdout, "stderr": stderr})()

    return run


def test_scontrol_update_is_a_noop_with_no_names(tmp_path, monkeypatch):
    monkeypatch.setattr(slurm, "SLURM_CONF", tmp_path / "slurm.conf")  # does not exist
    cmds = []
    monkeypatch.setattr(slurm, "run", _fake_run(cmds))

    slurm.scontrol_update([], "DOWN")

    assert cmds == []


def test_scontrol_update_is_a_noop_before_the_cluster_is_wired_up(tmp_path, monkeypatch):
    monkeypatch.setattr(slurm, "SLURM_CONF", tmp_path / "slurm.conf")
    cmds = []
    monkeypatch.setattr(slurm, "run", _fake_run(cmds))

    slurm.scontrol_update(["cp-compute-1"], "DOWN")

    assert cmds == []


def test_scontrol_update_builds_the_command_with_an_optional_reason(tmp_path, monkeypatch):
    conf = tmp_path / "slurm.conf"
    conf.write_text("NodeName=cp-compute-[1-2]\n")
    monkeypatch.setattr(slurm, "SLURM_CONF", conf)
    cmds = []
    monkeypatch.setattr(slurm, "run", _fake_run(cmds))

    slurm.scontrol_update(["cp-compute-1", "cp-compute-2"], "DOWN", reason="cluster rebuild")

    assert cmds == [
        [
            "scontrol",
            "update",
            "NodeName=cp-compute-1,cp-compute-2",
            "State=DOWN",
            "Reason=cluster rebuild",
        ]
    ]


def test_scontrol_update_omits_reason_when_not_given(tmp_path, monkeypatch):
    conf = tmp_path / "slurm.conf"
    conf.write_text("NodeName=cp-compute-1\n")
    monkeypatch.setattr(slurm, "SLURM_CONF", conf)
    cmds = []
    monkeypatch.setattr(slurm, "run", _fake_run(cmds))

    slurm.scontrol_update(["cp-compute-1"], "RESUME")

    assert cmds == [["scontrol", "update", "NodeName=cp-compute-1", "State=RESUME"]]


def test_jobs_on_nodes_is_empty_before_the_cluster_is_wired_up(tmp_path, monkeypatch):
    monkeypatch.setattr(slurm, "SLURM_CONF", tmp_path / "slurm.conf")
    assert slurm.jobs_on_nodes(["cp-compute-1"]) == []


def test_jobs_on_nodes_parses_one_id_per_line(tmp_path, monkeypatch):
    conf = tmp_path / "slurm.conf"
    conf.write_text("NodeName=cp-compute-1\n")
    monkeypatch.setattr(slurm, "SLURM_CONF", conf)
    monkeypatch.setattr(slurm, "run", _fake_run([], stdout="101\n102\n\n"))

    assert slurm.jobs_on_nodes(["cp-compute-1"]) == ["101", "102"]


def test_jobs_on_nodes_reports_rather_than_hides_a_squeue_failure(tmp_path, monkeypatch):
    """An empty list here decides whether it is safe to delete the nodes, so a
    squeue failure must not silently look like 'no jobs'."""
    conf = tmp_path / "slurm.conf"
    conf.write_text("NodeName=cp-compute-1\n")
    monkeypatch.setattr(slurm, "SLURM_CONF", conf)
    monkeypatch.setattr(slurm, "run", _fake_run([], returncode=1, stderr="squeue: error"))
    warnings = []
    monkeypatch.setattr(slurm, "warn", lambda *lines: warnings.append(lines))

    assert slurm.jobs_on_nodes(["cp-compute-1"]) == []
    assert warnings and "squeue: error" in warnings[0][0]


def test_running_jobs_is_zero_before_the_cluster_is_wired_up(tmp_path, monkeypatch):
    monkeypatch.setattr(slurm, "SLURM_CONF", tmp_path / "slurm.conf")
    assert slurm.running_jobs() == 0


def test_running_jobs_counts_nonblank_lines(tmp_path, monkeypatch):
    conf = tmp_path / "slurm.conf"
    conf.write_text("NodeName=cp-compute-1\n")
    monkeypatch.setattr(slurm, "SLURM_CONF", conf)
    monkeypatch.setattr(slurm, "run", _fake_run([], stdout="101\n102\n103\n"))

    assert slurm.running_jobs() == 3


def test_running_jobs_is_zero_when_squeue_fails(tmp_path, monkeypatch):
    conf = tmp_path / "slurm.conf"
    conf.write_text("NodeName=cp-compute-1\n")
    monkeypatch.setattr(slurm, "SLURM_CONF", conf)
    monkeypatch.setattr(slurm, "run", _fake_run([], returncode=1))

    assert slurm.running_jobs() == 0


def test_write_hosts_block_appends_when_no_managed_block_exists(tmp_path, monkeypatch):
    hosts = tmp_path / "hosts"
    hosts.write_text("127.0.0.1 localhost\n")
    monkeypatch.setattr(slurm, "Path", lambda p: hosts if p == "/etc/hosts" else Path(p))

    slurm.write_hosts_block([("cp-head", "10.0.0.53")])

    text = hosts.read_text()
    assert "127.0.0.1 localhost" in text
    assert slurm.HOSTS_BEGIN in text
    assert "10.0.0.53\tcp-head" in text
    assert slurm.HOSTS_END in text


def test_write_hosts_block_replaces_only_the_managed_block(tmp_path, monkeypatch):
    hosts = tmp_path / "hosts"
    hosts.write_text(
        "127.0.0.1 localhost\n"
        f"{slurm.HOSTS_BEGIN}\n10.0.0.5\tcp-compute-1\n{slurm.HOSTS_END}\n"
        "::1 localhost6\n"
    )
    monkeypatch.setattr(slurm, "Path", lambda p: hosts if p == "/etc/hosts" else Path(p))

    slurm.write_hosts_block([("cp-head", "10.0.0.53")])

    text = hosts.read_text()
    assert "cp-compute-1" not in text
    assert "10.0.0.53\tcp-head" in text
    assert "::1 localhost6" in text
    assert text.count(slurm.HOSTS_BEGIN) == 1
