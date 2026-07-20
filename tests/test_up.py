from pathlib import Path

import pytest

from openstack_orchestrator.up import nodes, slurmconf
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
    def __init__(self, name, ram=51200):
        self.name = name
        self.ram = ram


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


def reserve(node_mb, reserve_mb=None, frac=0.10, floor=2048):
    return nodes.reserve_for(
        node_mb, reserve_mb=reserve_mb, reserve_frac=frac, reserve_min_mb=floor
    )


@pytest.mark.parametrize(
    ("node_mb", "reserve_mb", "expected"),
    [
        (4096, None, 2048),  # floor applies on a small node
        (51200, None, 5120),  # the fraction of the node on a large one
        (51200, 6144, 6144),  # an absolute figure wins over the fraction
    ],
)
def test_reserve_for(node_mb, reserve_mb, expected):
    assert reserve(node_mb, reserve_mb) == expected


@pytest.mark.parametrize("measured", [4096, 8192, 51200])
def test_real_memory_is_the_measurement_untouched(measured, monkeypatch):
    """Nothing is held back from what the node reported. MemSpecLimit is the
    only thing kept from the scheduler, and Slurm applies that itself."""
    monkeypatch.setattr(nodes, "measure_memory", lambda ip: measured)
    real_memory, mem_spec_limit = nodes.plan_memory(
        [("cp-compute-1", "10.0.0.5")],
        FakeFlavor("m1.large"),
        reserve_mb=None,
        reserve_frac=0.10,
        reserve_min_mb=2048,
    )
    assert real_memory == measured
    assert mem_spec_limit == reserve(measured)


def test_plan_memory_refuses_a_reservation_that_leaves_nothing(monkeypatch):
    """Better to fail here than to write a slurm.conf on which nothing can run."""
    monkeypatch.setattr(nodes, "measure_memory", lambda ip: 4096)
    with pytest.raises(ClusterError) as excinfo:
        nodes.plan_memory(
            [("cp-compute-1", "10.0.0.5")],
            FakeFlavor("m1.small"),
            reserve_mb=None,
            reserve_frac=0.10,
            reserve_min_mb=999999,
        )
    assert "nothing schedulable" in str(excinfo.value)


def test_reserve_for_honours_a_custom_fraction_and_floor():
    """These are command options, so the policy has to actually be the caller's."""
    assert reserve(51200, frac=0.25, floor=0) == 12800
    assert reserve(51200, frac=0.0, floor=8192) == 8192


@pytest.mark.parametrize(
    ("indices", "expected"),
    [
        ([1], "cp-compute-1"),
        ([1, 2, 3], "cp-compute-[1-3]"),
        ([3, 1, 2], "cp-compute-[1-3]"),  # order must not matter
        ([1, 3], "cp-compute-[1,3]"),  # a gap must not become a range
    ],
)
def test_node_spec_for(indices, expected):
    assert slurmconf.node_spec_for("cp", indices) == expected


def test_slurm_conf_returntoservice_is_documented():
    """A non-default value with no rationale invites someone to 'fix' it."""
    text = Path(slurmconf.__file__).read_text()
    assert "ReturnToService=2" in text
    before = text.split("ReturnToService=2")[0]
    assert "Non-default" in before.rsplit("\n\n", 1)[-1]
