import pytest

from openstack_orchestrator.errors import ClusterError
from openstack_orchestrator.flavors.listing import flavor_rows


class FakeFlavor:
    def __init__(self, name, vcpus, ram, disk):
        self.name = name
        self.vcpus = vcpus
        self.ram = ram
        self.disk = disk


class FakeCompute:
    def __init__(self, flavors):
        self._flavors = flavors

    def flavors(self):
        return self._flavors


class FakeConn:
    def __init__(self, flavors):
        self.compute = FakeCompute(flavors)


def test_flavor_rows_sorted_by_ram_then_vcpus():
    conn = FakeConn(
        [
            FakeFlavor("m1.large", 16, 51200, 40),
            FakeFlavor("m1.small", 2, 4096, 10),
            FakeFlavor("m1.medium", 4, 8192, 20),
        ]
    )

    rows = flavor_rows(conn)

    assert [r[0] for r in rows] == ["m1.small", "m1.medium", "m1.large"]


def test_flavor_rows_breaks_ram_ties_by_vcpus():
    conn = FakeConn(
        [
            FakeFlavor("busy", 8, 8192, 20),
            FakeFlavor("idle", 2, 8192, 20),
        ]
    )

    rows = flavor_rows(conn)

    assert [r[0] for r in rows] == ["idle", "busy"]


def test_flavor_rows_refuses_an_empty_list():
    """Nothing visible to the credential is worth failing loudly over, not an
    empty table that looks like a working but flavor-less cluster."""
    with pytest.raises(ClusterError):
        flavor_rows(FakeConn([]))
