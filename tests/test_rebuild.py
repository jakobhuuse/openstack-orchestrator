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


class Flavor:
    def __init__(self, original_name=None, name=None):
        self.original_name = original_name
        self.name = name


class FullServer:
    def __init__(self, flavor):
        self.flavor = flavor


class FlavorCompute:
    def __init__(self, full_by_id, flavors_by_name):
        self._full_by_id = full_by_id
        self._flavors_by_name = flavors_by_name

    def get_server(self, server_id):
        return self._full_by_id[server_id]

    def find_flavor(self, name, ignore_missing=True):
        return self._flavors_by_name.get(name)


class FlavorConn:
    def __init__(self, full_by_id, flavors_by_name):
        self.compute = FlavorCompute(full_by_id, flavors_by_name)


class FakeFlavor:
    def __init__(self, id):
        self.id = id


def test_target_flavors_reads_back_the_current_flavor():
    """Rebuilding onto a different flavor would leave slurm.conf describing
    hardware that no longer matches, so the flavor is read back, not chosen."""
    targets = {"cp-compute-1": FakeServer("cp-compute-1")}
    conn = FlavorConn(
        full_by_id={"id-cp-compute-1": FullServer(Flavor(original_name="m1.large"))},
        flavors_by_name={"m1.large": FakeFlavor("flavor-id-1")},
    )

    assert replace.target_flavors(conn, targets) == {"cp-compute-1": "flavor-id-1"}


def test_target_flavors_refuses_when_the_flavor_cannot_be_resolved():
    """A node whose flavor cannot be looked up would make a rebuild guess at
    hardware, so this fails rather than silently picking something."""
    targets = {"cp-compute-1": FakeServer("cp-compute-1")}
    conn = FlavorConn(
        full_by_id={"id-cp-compute-1": FullServer(Flavor(original_name="m1.deleted"))},
        flavors_by_name={},
    )

    with pytest.raises(ClusterError) as excinfo:
        replace.target_flavors(conn, targets)
    assert "cp-compute-1" in str(excinfo.value)


def test_blocking_jobs_delegates_to_jobs_on_nodes(monkeypatch):
    seen = {}

    def fake_jobs_on_nodes(names):
        seen["names"] = names
        return ["101"]

    monkeypatch.setattr(replace, "jobs_on_nodes", fake_jobs_on_nodes)

    result = replace.blocking_jobs(
        {"cp-compute-1": FakeServer("cp-compute-1"), "cp-compute-2": None}
    )

    assert result == ["101"]
    assert sorted(seen["names"]) == ["cp-compute-1", "cp-compute-2"]
