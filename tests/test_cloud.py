import keystoneauth1.exceptions as keystone_exceptions
import pytest

from openstack_orchestrator.errors import ClusterError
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


def test_attr_reads_an_object_attribute():
    assert cloud.attr(FakeFlavorAttr(name="m1.large"), "name") == "m1.large"


def test_attr_reads_a_dict_key():
    assert cloud.attr({"name": "m1.large"}, "name") == "m1.large"


def test_attr_returns_the_default_for_none():
    assert cloud.attr(None, "name", "fallback") == "fallback"


def test_attr_returns_the_default_when_missing():
    assert cloud.attr({}, "name", "fallback") == "fallback"
    assert cloud.attr(FakeFlavorAttr(), "missing", "fallback") == "fallback"


class FakeFlavorAttr:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


def test_connect_wraps_a_connection_failure_in_a_cluster_error(monkeypatch):
    def boom(cloud_name):
        raise RuntimeError("no clouds.yaml found")

    monkeypatch.setattr(cloud.openstack, "connect", boom)

    with pytest.raises(ClusterError) as excinfo:
        cloud.connect()
    assert "could not connect to OpenStack" in str(excinfo.value)


def test_connect_returns_whatever_the_sdk_gives_back(monkeypatch):
    monkeypatch.setattr(cloud.openstack, "connect", lambda cloud: "a-real-connection")
    assert cloud.connect() == "a-real-connection"


def test_self_id_reads_the_uuid_from_the_metadata_service(monkeypatch):
    import io

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(
        cloud.urllib.request,
        "urlopen",
        lambda url, timeout=10: FakeResponse(b'{"uuid": "e21b48ef-0000"}'),
    )

    assert cloud.self_id() == "e21b48ef-0000"


def test_self_id_wraps_a_failure_in_a_cluster_error(monkeypatch):
    def boom(url, timeout=10):
        raise TimeoutError("metadata service unreachable")

    monkeypatch.setattr(cloud.urllib.request, "urlopen", boom)

    with pytest.raises(ClusterError) as excinfo:
        cloud.self_id()
    assert "could not read instance metadata" in str(excinfo.value)


class DiscoverServer:
    def __init__(self, id, name, addresses, security_groups, image):
        self.id = id
        self.name = name
        self.addresses = addresses
        self.security_groups = security_groups
        self.image = image


class DiscoverNetwork:
    def __init__(self, id):
        self.id = id


class DiscoverSubnet:
    def __init__(self, cidr):
        self.cidr = cidr


class DiscoverCompute:
    def __init__(self, server):
        self._server = server

    def get_server(self, server_id):
        return self._server


class DiscoverNetworkAPI:
    def __init__(self, network, subnets):
        self._network = network
        self._subnets = subnets

    def find_network(self, name, ignore_missing=False):
        return self._network

    def subnets(self, network_id):
        return self._subnets


class DiscoverConn:
    def __init__(self, server, network, subnets):
        self.compute = DiscoverCompute(server)
        self.network = DiscoverNetworkAPI(network, subnets)


FIXED_ADDR = {"OS-EXT-IPS:type": "fixed", "addr": "10.0.0.53"}


def _discover_server(**overrides):
    defaults = dict(
        id="head-1",
        name="cp-head",
        addresses={"cp-net": [FIXED_ADDR]},
        security_groups=[{"name": "slurm-cluster"}],
        image={"id": "img-123"},
    )
    defaults.update(overrides)
    return DiscoverServer(**defaults)


_DEFAULT_SUBNETS = [DiscoverSubnet("10.0.0.0/24")]


def _discover_conn(server, monkeypatch, subnets=_DEFAULT_SUBNETS):
    monkeypatch.setattr(cloud, "self_id", lambda: "head-1")
    network = DiscoverNetwork(id="net-1")
    return DiscoverConn(server, network, subnets)


def test_discover_returns_everything_about_the_head(monkeypatch):
    server = _discover_server()
    conn = _discover_conn(server, monkeypatch)

    facts = cloud.discover(conn)

    assert facts == {
        "id": "head-1",
        "name": "cp-head",
        "ip": "10.0.0.53",
        "network": "cp-net",
        "network_id": "net-1",
        "cidrs": ["10.0.0.0/24"],
        "security_groups": ["slurm-cluster"],
        "image_id": "img-123",
    }


def test_discover_falls_back_to_the_boot_volumes_image(monkeypatch):
    server = _discover_server(image=None)
    conn = _discover_conn(server, monkeypatch)
    monkeypatch.setattr(cloud, "boot_volume_image_id", lambda conn, srv: "img-from-volume")

    facts = cloud.discover(conn)

    assert facts["image_id"] == "img-from-volume"


def test_discover_raises_when_the_instance_is_not_found(monkeypatch):
    monkeypatch.setattr(cloud, "self_id", lambda: "head-1")
    conn = DiscoverConn(None, DiscoverNetwork("net-1"), [])

    with pytest.raises(ClusterError) as excinfo:
        cloud.discover(conn)
    assert "could not find this instance" in str(excinfo.value)


def test_discover_raises_with_no_network_attached(monkeypatch):
    server = _discover_server(addresses={})
    conn = _discover_conn(server, monkeypatch)

    with pytest.raises(ClusterError) as excinfo:
        cloud.discover(conn)
    assert "no network attached" in str(excinfo.value)


def test_discover_raises_with_no_fixed_ip(monkeypatch):
    server = _discover_server(
        addresses={"cp-net": [{"OS-EXT-IPS:type": "floating", "addr": "1.2.3.4"}]}
    )
    conn = _discover_conn(server, monkeypatch)

    with pytest.raises(ClusterError) as excinfo:
        cloud.discover(conn)
    assert "no fixed IP" in str(excinfo.value)


def test_discover_raises_when_the_network_has_no_subnet(monkeypatch):
    server = _discover_server()
    conn = _discover_conn(server, monkeypatch, subnets=[])

    with pytest.raises(ClusterError) as excinfo:
        cloud.discover(conn)
    assert "no subnet" in str(excinfo.value)


def test_discover_raises_with_no_security_group(monkeypatch):
    server = _discover_server(security_groups=[])
    conn = _discover_conn(server, monkeypatch)

    with pytest.raises(ClusterError) as excinfo:
        cloud.discover(conn)
    assert "no security group" in str(excinfo.value)


def test_discover_raises_when_no_image_can_be_traced(monkeypatch):
    server = _discover_server(image=None)
    conn = _discover_conn(server, monkeypatch)
    monkeypatch.setattr(cloud, "boot_volume_image_id", lambda conn, srv: None)

    with pytest.raises(ClusterError) as excinfo:
        cloud.discover(conn)
    assert "could not determine this instance's image" in str(excinfo.value)
