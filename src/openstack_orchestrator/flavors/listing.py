"""The flavors this credential can see."""

from openstack_orchestrator.utils.errors import ClusterError


def flavor_rows(conn):
    """(name, vcpus, ram, disk) per flavor, smallest memory first.

    Reported as the API gives them. What a job can actually request is lower,
    but by an amount only a booted node can settle, so `cluster up` measures one
    rather than anything here guessing.
    """
    rows = [(f.name, f.vcpus, f.ram, f.disk) for f in conn.compute.flavors()]
    if not rows:
        raise ClusterError("no flavors visible to this credential")
    rows.sort(key=lambda r: (r[2], r[1]))
    return rows
