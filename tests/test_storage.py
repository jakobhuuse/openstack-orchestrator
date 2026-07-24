"""utils/storage.py: what every command needs to know about the shared /data."""

from pathlib import Path

import pytest

from openstack_orchestrator.errors import ClusterError
from openstack_orchestrator.utils import storage


def _fake_run(recorder, returncode=0, stdout=""):
    def run(cmd, **kw):
        recorder.append(cmd)
        return type("R", (), {"returncode": returncode, "stdout": stdout})()

    return run


def test_data_device_returns_the_mounted_source(monkeypatch):
    monkeypatch.setattr(storage, "run", _fake_run([], stdout="/dev/vdb\n"))
    assert storage.data_device() == "/dev/vdb"


def test_data_device_is_none_when_nothing_is_mounted(monkeypatch):
    monkeypatch.setattr(storage, "run", _fake_run([], returncode=1))
    assert storage.data_device() is None


def test_write_exports_lists_one_line_per_node(tmp_path, monkeypatch):
    exports = tmp_path / "exports"
    monkeypatch.setattr(storage, "Path", lambda p: exports if p == "/etc/exports" else Path(p))
    cmds = []
    monkeypatch.setattr(storage, "run", _fake_run(cmds))

    storage.write_exports(["10.0.0.5", "10.0.0.6"])

    text = exports.read_text()
    assert "/data 10.0.0.5(rw,async,no_subtree_check)" in text
    assert "/data 10.0.0.6(rw,async,no_subtree_check)" in text
    assert ["systemctl", "enable", "--now", "nfs-kernel-server"] in cmds
    assert ["exportfs", "-ra"] in cmds


def test_write_exports_with_no_nodes_still_clears_the_file(tmp_path, monkeypatch):
    exports = tmp_path / "exports"
    exports.write_text("/data 10.0.0.5(rw,async,no_subtree_check)\n")
    monkeypatch.setattr(storage, "Path", lambda p: exports if p == "/etc/exports" else Path(p))
    monkeypatch.setattr(storage, "run", _fake_run([]))

    storage.write_exports([])

    assert exports.read_text() == ""


def test_write_exports_raises_when_exportfs_fails(tmp_path, monkeypatch):
    exports = tmp_path / "exports"
    monkeypatch.setattr(storage, "Path", lambda p: exports if p == "/etc/exports" else Path(p))
    monkeypatch.setattr(storage, "run", _fake_run([], returncode=1))

    with pytest.raises(ClusterError):
        storage.write_exports(["10.0.0.5"])
