from pathlib import Path

import pytest

from openstack_orchestrator.utils import cloud, slurm


@pytest.mark.parametrize(
    ("total", "override", "expected_reserve"),
    [
        (4096, None, 2048),  # floor applies on a small node
        (51200, None, 5068),  # 10% of RealMemory on a large one
        (51200, 6144, 6144),  # explicit override wins
    ],
)
def test_memory_plan_reserves(total, override, expected_reserve):
    real, reserve, schedulable = slurm.memory_plan(total, override)
    assert reserve == expected_reserve
    assert real < total, "RealMemory must sit under what the node reports"
    assert schedulable == real - reserve


def test_memory_plan_never_reports_negative_schedulable():
    _, _, schedulable = slurm.memory_plan(1024, 999999)
    assert schedulable == 0


@pytest.mark.parametrize(
    ("name", "index"),
    [("cp-compute-1", 1), ("cp-compute-12", 12), ("cp-head", 0), ("weird", 0)],
)
def test_node_index(name, index):
    assert cloud.node_index(name) == index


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
    assert slurm.node_spec_for("cp", indices) == expected


def test_slurm_conf_returntoservice_is_documented():
    """A non-default value with no rationale invites someone to 'fix' it."""
    text = Path(slurm.__file__).read_text()
    assert "ReturnToService=2" in text
    before = text.split("ReturnToService=2")[0]
    assert "Non-default" in before.rsplit("\n\n", 1)[-1]
