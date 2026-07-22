import keystoneauth1.exceptions as keystone_exceptions
import pytest

from openstack_orchestrator.utils import cloud


def test_api_retry_retries_a_dropped_connection(monkeypatch):
    """A connection aborting mid-request is exactly the kind of transient
    failure this exists to paper over, and keystoneauth1 agrees: it is a
    RetriableConnectionFailure. Previously this fell through to `else: raise`,
    propagating immediately with zero retries."""
    monkeypatch.setattr(cloud.time, "sleep", lambda _seconds: None)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise keystone_exceptions.ConnectFailure("Connection aborted")
        return "ok"

    assert cloud.api_retry(flaky, tries=5, delay=0) == "ok"
    assert len(calls) == 3


def test_api_retry_gives_up_after_its_tries_are_exhausted(monkeypatch):
    monkeypatch.setattr(cloud.time, "sleep", lambda _seconds: None)

    def always_drops():
        raise keystone_exceptions.ConnectFailure("Connection aborted")

    with pytest.raises(keystone_exceptions.ConnectFailure):
        cloud.api_retry(always_drops, tries=3, delay=0)


class FakeServer:
    def __init__(self, root_device_name):
        self.id = "head-1"
        self.root_device_name = root_device_name


class FakeAttachment:
    def __init__(self, device, volume_id):
        self.device = device
        self.volume_id = volume_id


class FakeVolume:
    def __init__(self, volume_image_metadata):
        self.volume_image_metadata = volume_image_metadata


class FakeCompute:
    def __init__(self, attachments):
        self._attachments = attachments

    def volume_attachments(self, server_id):
        return self._attachments


class FakeBlockStorage:
    def __init__(self, volumes_by_id):
        self._volumes = volumes_by_id

    def get_volume(self, volume_id):
        return self._volumes[volume_id]


class FakeConn:
    def __init__(self, attachments, volumes_by_id):
        self.compute = FakeCompute(attachments)
        self.block_storage = FakeBlockStorage(volumes_by_id)


def test_boot_volume_image_id_reads_cinder_metadata_for_the_root_device():
    """A boot-from-volume head has no image of its own; Cinder remembers what
    the volume was created from, regardless of the volume's size."""
    conn = FakeConn(
        attachments=[FakeAttachment("/dev/vda", "vol-root")],
        volumes_by_id={"vol-root": FakeVolume({"image_id": "img-123"})},
    )
    assert cloud.boot_volume_image_id(conn, FakeServer("/dev/vda")) == "img-123"


def test_boot_volume_image_id_ignores_attachments_that_are_not_the_root_device():
    """/data can already be attached by the time this runs; only the root disk's
    own attachment should be consulted."""
    conn = FakeConn(
        attachments=[
            FakeAttachment("/dev/vdb", "vol-data"),
            FakeAttachment("/dev/vda", "vol-root"),
        ],
        volumes_by_id={
            "vol-data": FakeVolume({"image_id": "wrong-image"}),
            "vol-root": FakeVolume({"image_id": "img-123"}),
        },
    )
    assert cloud.boot_volume_image_id(conn, FakeServer("/dev/vda")) == "img-123"


def test_boot_volume_image_id_none_without_a_root_device_name():
    conn = FakeConn(attachments=[], volumes_by_id={})
    assert cloud.boot_volume_image_id(conn, FakeServer(None)) is None


def test_boot_volume_image_id_none_when_the_volume_has_no_image_metadata():
    """The volume was not created from an image (e.g. blank), so there is
    nothing to copy for compute nodes."""
    conn = FakeConn(
        attachments=[FakeAttachment("/dev/vda", "vol-root")],
        volumes_by_id={"vol-root": FakeVolume(None)},
    )
    assert cloud.boot_volume_image_id(conn, FakeServer("/dev/vda")) is None


class NodeServer:
    def __init__(self, name, addresses):
        self.id = f"id-{name}"
        self.name = name
        self.addresses = addresses


class NodeCompute:
    def __init__(self, servers_by_id):
        self._servers_by_id = servers_by_id

    def get_server(self, server_id):
        return self._servers_by_id[server_id]


class NodeConn:
    def __init__(self, servers_by_id):
        self.compute = NodeCompute(servers_by_id)


def test_node_entries_excludes_a_node_with_no_fixed_ip(monkeypatch):
    """One node without a fixed IP (stuck in ERROR, or mid-rebuild elsewhere in
    the cluster) must not abort /etc/hosts and the /data export for every other
    node. Matches how `compute_node_ips` in volume/data.py already tolerates
    the same situation."""
    fixed_addr = {"OS-EXT-IPS:type": "fixed", "addr": "10.0.0.5"}
    good = NodeServer("slurm-compute-1", {"net": [fixed_addr]})
    broken = NodeServer("slurm-compute-12", {"net": []})
    conn = NodeConn({good.id: good, broken.id: broken})
    monkeypatch.setattr(cloud, "existing_nodes", lambda conn, cluster_name: [good, broken])

    entries = cloud.node_entries(conn, {"network": "net"}, "slurm")

    assert entries == [("slurm-compute-1", "10.0.0.5")]


def test_node_entries_all_present_when_every_node_has_an_ip(monkeypatch):
    a = NodeServer("slurm-compute-1", {"net": [{"OS-EXT-IPS:type": "fixed", "addr": "10.0.0.5"}]})
    b = NodeServer("slurm-compute-2", {"net": [{"OS-EXT-IPS:type": "fixed", "addr": "10.0.0.6"}]})
    conn = NodeConn({a.id: a, b.id: b})
    monkeypatch.setattr(cloud, "existing_nodes", lambda conn, cluster_name: [a, b])

    entries = cloud.node_entries(conn, {"network": "net"}, "slurm")

    assert entries == [("slurm-compute-1", "10.0.0.5"), ("slurm-compute-2", "10.0.0.6")]
