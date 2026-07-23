import pytest

from openstack_orchestrator.errors import ClusterError
from openstack_orchestrator.rebuild import replace


class FakeServer:
    def __init__(self, name):
        self.name = name
        self.id = f"id-{name}"
        self.metadata = {"cluster": "cp", "role": "compute"}
        self.status = "ACTIVE"


class FakeCompute:
    def __init__(self, servers):
        self._servers = servers

    def servers(self, details=True):
        return self._servers


class FakeConn:
    def __init__(self, names):
        self.compute = FakeCompute([FakeServer(n) for n in names])


NODES = ["cp-compute-1", "cp-compute-2", "cp-compute-3"]


@pytest.mark.parametrize(
    ("specs", "expected"),
    [
        (["3"], ["cp-compute-3"]),
        (["cp-compute-3"], ["cp-compute-3"]),
        (["1", "cp-compute-3"], ["cp-compute-1", "cp-compute-3"]),
        (["2", "2"], ["cp-compute-2"]),  # duplicates collapse
    ],
)
def test_resolve_targets_accepts_names_and_indices(specs, expected):
    targets = replace.resolve_targets(FakeConn(NODES), "cp", specs)
    assert list(targets) == expected


def test_resolve_targets_rejects_an_index_that_does_not_exist():
    """Rebuilding something absent is `cluster up`'s job, and the error says so."""
    with pytest.raises(ClusterError) as excinfo:
        replace.resolve_targets(FakeConn(NODES), "cp", ["9"])
    message = str(excinfo.value)
    assert "cp-compute-9" in message
    assert "cluster up" in message
