"""volume/manage.py: create/list/attach/detach around the shared /data volume."""

import pytest

from openstack_orchestrator.errors import ClusterError
from openstack_orchestrator.volume import manage


class FakeVolume:
    def __init__(self, id, name, size=100, status="available", attachments=None):
        self.id = id
        self.name = name
        self.size = size
        self.status = status
        self.attachments = attachments or []


class FakeServer:
    def __init__(self, id, name):
        self.id = id
        self.name = name


class FakeBlockStorage:
    def __init__(self, volumes=(), by_name=None):
        self._volumes = list(volumes)
        self._by_name = by_name or {}
        self.created = []
        self.waited = []

    def volumes(self):
        return self._volumes

    def find_volume(self, name, ignore_missing=True):
        return self._by_name.get(name)

    def create_volume(self, size, name):
        vol = FakeVolume("new-id", name, size=size)
        self.created.append(vol)
        return vol

    def wait_for_status(self, vol, status, failures, wait):
        self.waited.append((vol, status))


class FakeCompute:
    def __init__(self, servers=()):
        self._servers = list(servers)

    def servers(self):
        return self._servers


class FakeConn:
    def __init__(self, volumes=(), by_name=None, servers=()):
        self.block_storage = FakeBlockStorage(volumes, by_name)
        self.compute = FakeCompute(servers)


def test_volume_rows_is_empty_when_the_project_has_no_volumes():
    assert manage.volume_rows(FakeConn(volumes=[])) == []


def test_volume_rows_sorted_by_name_and_shows_where_attached():
    conn = FakeConn(
        volumes=[
            FakeVolume(
                "id-b", "cp-data", attachments=[{"server_id": "srv-1", "device": "/dev/vdb"}]
            ),
            FakeVolume("id-a", "archive", attachments=[]),
        ],
        servers=[FakeServer("srv-1", "cp-head")],
    )

    rows = manage.volume_rows(conn)

    assert [r[0] for r in rows] == ["archive", "cp-data"]
    assert rows[0][3] == "-"
    assert rows[1][3] == "cp-head:/dev/vdb"


def test_volume_rows_falls_back_to_a_short_server_id_when_unknown():
    """The server that held it may already be gone; still say something useful."""
    conn = FakeConn(
        volumes=[FakeVolume("id-a", "cp-data", attachments=[{"server_id": "unknown-server-id"}])],
        servers=[],
    )

    rows = manage.volume_rows(conn)

    assert rows[0][3] == "unknown-:?"


def test_volume_rows_names_an_unnamed_volume():
    conn = FakeConn(volumes=[FakeVolume("id-a", None)])
    rows = manage.volume_rows(conn)
    assert rows[0][0] == "(unnamed)"


def test_create_volume_refuses_a_duplicate_name():
    conn = FakeConn(by_name={"cp-data": FakeVolume("id-a", "cp-data")})
    with pytest.raises(ClusterError) as excinfo:
        manage.create_volume(conn, "cp-data", 100)
    assert "cp-data" in str(excinfo.value)


def test_create_volume_creates_and_waits_for_available():
    conn = FakeConn(by_name={})
    manage.create_volume(conn, "cp-data", 100)
    assert conn.block_storage.created[0].name == "cp-data"
    assert conn.block_storage.created[0].size == 100
    assert conn.block_storage.waited == [(conn.block_storage.created[0], "available")]


def test_find_volume_raises_a_helpful_error_when_missing():
    conn = FakeConn(by_name={})
    with pytest.raises(ClusterError) as excinfo:
        manage.find_volume(conn, "cp-data")
    assert "cp-data" in str(excinfo.value)
    assert "volume list" in str(excinfo.value)


def test_find_volume_returns_the_match():
    vol = FakeVolume("id-a", "cp-data")
    conn = FakeConn(by_name={"cp-data": vol})
    assert manage.find_volume(conn, "cp-data") is vol


def test_attached_here_filters_to_this_servers_attachments():
    vol = FakeVolume(
        "id-a",
        "cp-data",
        attachments=[{"server_id": "other"}, {"server_id": "head-1", "device": "/dev/vdb"}],
    )
    assert manage.attached_here(vol, {"id": "head-1"}) == [
        {"server_id": "head-1", "device": "/dev/vdb"}
    ]


def test_attached_here_is_empty_when_nothing_matches():
    vol = FakeVolume("id-a", "cp-data", attachments=[{"server_id": "other"}])
    assert manage.attached_here(vol, {"id": "head-1"}) == []


FACTS = {"id": "head-1", "name": "cp-head"}


def test_attach_volume_reruns_setup_when_already_attached_here(monkeypatch):
    """A repair re-run, not a fresh attach: `_attach_and_await_device` must not
    be called again, since the volume is already attached."""
    vol = FakeVolume("id-a", "cp-data", attachments=[{"server_id": "head-1", "device": "/dev/vdb"}])
    monkeypatch.setattr(manage, "find_volume", lambda conn, name: vol)
    monkeypatch.setattr(manage, "compute_node_ips", lambda conn, facts, cn: ["10.0.0.5"])
    monkeypatch.setattr(manage, "refresh_data_mounts", lambda *a: None)
    attach_calls = []
    monkeypatch.setattr(
        manage,
        "_attach_and_await_device",
        lambda *a: attach_calls.append(a) or "/dev/should-not-run",
    )
    setup_calls = []
    monkeypatch.setattr(
        manage,
        "setup_data",
        lambda dev, ff, ips, threads: setup_calls.append((dev, ff, ips, threads)),
    )

    manage.attach_volume("conn", FACTS, "cp", "cp-data", False, 128)

    assert attach_calls == []
    assert setup_calls == [("/dev/vdb", False, ["10.0.0.5"], 128)]


def test_attach_volume_refuses_when_attached_here_with_no_device(monkeypatch):
    vol = FakeVolume("id-a", "cp-data", attachments=[{"server_id": "head-1"}])
    monkeypatch.setattr(manage, "find_volume", lambda conn, name: vol)

    with pytest.raises(ClusterError) as excinfo:
        manage.attach_volume("conn", FACTS, "cp", "cp-data", False, 128)
    assert "cp-data" in str(excinfo.value)


def test_attach_volume_refuses_a_volume_attached_elsewhere(monkeypatch):
    vol = FakeVolume("id-a", "cp-data", status="in-use", attachments=[{"server_id": "other"}])
    monkeypatch.setattr(manage, "find_volume", lambda conn, name: vol)

    with pytest.raises(ClusterError) as excinfo:
        manage.attach_volume("conn", FACTS, "cp", "cp-data", False, 128)
    assert "in-use" in str(excinfo.value)


def test_attach_volume_refuses_when_data_is_already_mounted_elsewhere(monkeypatch):
    vol = FakeVolume("id-a", "cp-data", status="available", attachments=[])
    monkeypatch.setattr(manage, "find_volume", lambda conn, name: vol)
    monkeypatch.setattr(manage, "data_device", lambda: "/dev/vdc")

    with pytest.raises(ClusterError) as excinfo:
        manage.attach_volume("conn", FACTS, "cp", "cp-data", False, 128)
    assert "/dev/vdc" in str(excinfo.value)
    assert "cp-data" in str(excinfo.value)


def test_attach_volume_attaches_and_sets_up_when_nothing_is_mounted(monkeypatch):
    vol = FakeVolume("id-a", "cp-data", status="available", attachments=[])
    monkeypatch.setattr(manage, "find_volume", lambda conn, name: vol)
    monkeypatch.setattr(manage, "data_device", lambda: None)
    monkeypatch.setattr(manage, "compute_node_ips", lambda conn, facts, cn: ["10.0.0.5"])
    refreshed = []
    monkeypatch.setattr(manage, "refresh_data_mounts", lambda *a: refreshed.append(a))
    monkeypatch.setattr(manage, "_attach_and_await_device", lambda conn, facts, v, name: "/dev/vdb")
    setup_calls = []
    monkeypatch.setattr(
        manage,
        "setup_data",
        lambda dev, ff, ips, threads: setup_calls.append((dev, ff, ips, threads)),
    )

    manage.attach_volume("conn", FACTS, "cp", "cp-data", True, 64)

    assert setup_calls == [("/dev/vdb", True, ["10.0.0.5"], 64)]
    assert len(refreshed) == 1


def test_detach_volume_refuses_a_volume_not_attached_here(monkeypatch):
    """Guard checked before anything touches /etc/exports, /etc/fstab or the
    attachment, so this must not need a real filesystem to test."""
    vol = FakeVolume("id-a", "cp-data", attachments=[{"server_id": "someone-else"}])
    monkeypatch.setattr(manage, "find_volume", lambda conn, name: vol)

    with pytest.raises(ClusterError) as excinfo:
        manage.detach_volume("conn", FACTS, "cp", "cp-data")
    assert "cp-data" in str(excinfo.value)
