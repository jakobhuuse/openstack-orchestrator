"""volume/data.py: turning an attached Cinder volume into /data.

make_filesystem in particular must never reformat a volume that holds data by
accident, so its branches get the most scrutiny.
"""

import pytest

from openstack_orchestrator.errors import ClusterError
from openstack_orchestrator.volume import data


def _fake_run(recorder, returncode=0, stdout=""):
    def run(cmd, **kw):
        recorder.append(cmd)
        return type("R", (), {"returncode": returncode, "stdout": stdout})()

    return run


def test_block_devices_splits_lsblk_output(monkeypatch):
    monkeypatch.setattr(data, "run", _fake_run([], stdout="/dev/vda\n/dev/vdb\n"))
    assert data.block_devices() == {"/dev/vda", "/dev/vdb"}


def test_blkid_strips_the_output(monkeypatch):
    monkeypatch.setattr(data, "run", _fake_run([], stdout="xfs\n"))
    assert data.blkid("/dev/vdb", "TYPE") == "xfs"


def test_make_filesystem_keeps_an_existing_xfs(monkeypatch):
    cmds = []
    monkeypatch.setattr(data, "blkid", lambda dev, field: "xfs")
    monkeypatch.setattr(data, "run", _fake_run(cmds))

    data.make_filesystem("/dev/vdb", force_format=False)

    assert cmds == []


def test_make_filesystem_formats_a_blank_device(monkeypatch):
    cmds = []
    monkeypatch.setattr(data, "blkid", lambda dev, field: "")
    monkeypatch.setattr(data, "run", _fake_run(cmds))

    data.make_filesystem("/dev/vdb", force_format=False)

    assert cmds == [["mkfs.xfs", "-f", "/dev/vdb"]]


def test_make_filesystem_refuses_to_reformat_a_populated_non_xfs_device(monkeypatch):
    """The single most important guard in the tool: a volume named on the
    command line is not a promise that it is empty."""
    cmds = []
    monkeypatch.setattr(data, "blkid", lambda dev, field: "ext4")
    monkeypatch.setattr(data, "run", _fake_run(cmds))

    with pytest.raises(ClusterError) as excinfo:
        data.make_filesystem("/dev/vdb", force_format=False)

    assert "ext4" in str(excinfo.value)
    assert cmds == []  # nothing destructive ran


def test_make_filesystem_force_format_wipes_then_formats(monkeypatch):
    cmds = []
    monkeypatch.setattr(data, "blkid", lambda dev, field: "ext4")
    monkeypatch.setattr(data, "run", _fake_run(cmds))

    data.make_filesystem("/dev/vdb", force_format=True)

    assert cmds == [["wipefs", "-a", "/dev/vdb"], ["mkfs.xfs", "-f", "/dev/vdb"]]


def test_make_filesystem_raises_when_mkfs_fails(monkeypatch):
    monkeypatch.setattr(data, "blkid", lambda dev, field: "")
    monkeypatch.setattr(data, "run", _fake_run([], returncode=1))

    with pytest.raises(ClusterError):
        data.make_filesystem("/dev/vdb", force_format=False)


def test_setup_data_refuses_a_different_volume_while_one_is_already_mounted(monkeypatch):
    monkeypatch.setattr(data, "data_device", lambda: "/dev/vdc")
    called = []
    monkeypatch.setattr(data, "make_filesystem", lambda *a: called.append("make_filesystem"))

    with pytest.raises(ClusterError) as excinfo:
        data.setup_data("/dev/vdb", False, ["10.0.0.5"], 128)

    assert "/dev/vdc" in str(excinfo.value)
    assert called == []


def test_setup_data_proceeds_when_re_running_on_the_same_device(monkeypatch):
    """attach_volume's repair path: /data is already this exact device, so
    setup should re-run rather than refuse."""
    order = []
    monkeypatch.setattr(data, "data_device", lambda: "/dev/vdb")
    monkeypatch.setattr(
        data, "make_filesystem", lambda dev, ff: order.append(("make_filesystem", dev, ff))
    )
    monkeypatch.setattr(data, "mount_data", lambda dev: order.append(("mount_data", dev)))
    monkeypatch.setattr(
        data,
        "configure_nfsd_threads",
        lambda threads: order.append(("configure_nfsd_threads", threads)),
    )
    monkeypatch.setattr(data, "write_exports", lambda ips: order.append(("write_exports", ips)))

    data.setup_data("/dev/vdb", True, ["10.0.0.5"], 128)

    assert order == [
        ("make_filesystem", "/dev/vdb", True),
        ("mount_data", "/dev/vdb"),
        ("configure_nfsd_threads", 128),
        ("write_exports", ["10.0.0.5"]),
    ]


class FakeServer:
    def __init__(self, id, status):
        self.id = id
        self.status = status


class FakeCompute:
    def __init__(self, full_by_id):
        self._full_by_id = full_by_id

    def get_server(self, server_id):
        return self._full_by_id[server_id]


class FakeConn:
    def __init__(self, full_by_id):
        self.compute = FakeCompute(full_by_id)


FACTS = {"network": "net"}


def test_refresh_data_mounts_only_touches_active_nodes_with_an_ip(monkeypatch):
    active_with_ip = FakeServer("id-1", "ACTIVE")
    active_without_ip = FakeServer("id-2", "ACTIVE")
    building = FakeServer("id-3", "BUILD")
    conn = FakeConn({"id-1": "full-1", "id-2": "full-2"})
    monkeypatch.setattr(
        data, "existing_nodes", lambda conn, cn: [active_with_ip, active_without_ip, building]
    )
    monkeypatch.setattr(
        data, "server_ip", lambda full, net: "10.0.0.5" if full == "full-1" else None
    )
    sshed = []
    monkeypatch.setattr(data, "ssh", lambda ip, cmd, timeout=30: sshed.append((ip, timeout)))

    data.refresh_data_mounts(conn, FACTS, "cp")

    assert sshed == [("10.0.0.5", 30)]


def test_refresh_data_mounts_is_a_noop_with_no_active_nodes(monkeypatch):
    monkeypatch.setattr(data, "existing_nodes", lambda conn, cn: [])
    sshed = []
    monkeypatch.setattr(data, "ssh", lambda *a, **kw: sshed.append(a))

    data.refresh_data_mounts(FakeConn({}), FACTS, "cp")

    assert sshed == []
