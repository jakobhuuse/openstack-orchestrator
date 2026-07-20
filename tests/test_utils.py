import pytest

from openstack_orchestrator.utils import cloud


@pytest.mark.parametrize(
    ("name", "index"),
    [("cp-compute-1", 1), ("cp-compute-12", 12), ("cp-head", 0), ("weird", 0)],
)
def test_node_index(name, index):
    assert cloud.node_index(name) == index
