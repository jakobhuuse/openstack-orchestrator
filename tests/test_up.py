import pytest

from openstack_orchestrator.up import nodes
from openstack_orchestrator.utils import ClusterError


class FakeServer:
    def __init__(self, name, status="ACTIVE"):
        self.name = name
        self.status = status


@pytest.mark.parametrize(
    ("have", "want", "expected"),
    [
        ([], 3, [1, 2, 3]),
        (["cp-compute-1", "cp-compute-2"], 4, [3, 4]),
        (["cp-compute-1", "cp-compute-3"], 3, [2]),  # fills the gap, not index 4
        (["cp-compute-1", "cp-compute-2"], 2, []),  # already satisfied
        (["cp-compute-1", "cp-compute-2"], 1, []),  # never deletes to shrink
    ],
)
def test_missing_indices(have, want, expected):
    assert nodes.missing_indices([FakeServer(n) for n in have], want) == expected


class FakeCompute:
    def __init__(self, flavors):
        self._flavors = flavors

    def find_flavor(self, name, ignore_missing=True):
        return next((f for f in self._flavors if f.name == name), None)

    def flavors(self):
        return self._flavors


class FakeConn:
    def __init__(self, flavors):
        self.compute = FakeCompute(flavors)


class FakeFlavor:
    def __init__(self, name):
        self.name = name


def test_find_flavor_returns_the_match():
    conn = FakeConn([FakeFlavor("m1.large")])
    assert nodes.find_flavor(conn, "m1.large").name == "m1.large"


def test_find_flavor_lists_what_is_available_when_wrong():
    """The error is only useful if it says what could have been typed instead."""
    conn = FakeConn([FakeFlavor("m1.small"), FakeFlavor("m1.large")])
    with pytest.raises(ClusterError) as excinfo:
        nodes.find_flavor(conn, "m1.enormous")
    message = str(excinfo.value)
    assert "m1.enormous" in message
    assert "m1.large" in message and "m1.small" in message
