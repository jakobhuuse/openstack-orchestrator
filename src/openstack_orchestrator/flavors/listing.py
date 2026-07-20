"""What each flavor would actually leave for jobs."""

from openstack_orchestrator.utils.errors import ClusterError
from openstack_orchestrator.utils.slurm import FLAVOR_MEM_EST_FRAC, memory_plan


def flavor_rows(conn):
    """(name, vcpus, ram, disk, schedulable) per flavor, smallest memory first.

    Schedulable memory is estimated rather than measured: no node exists yet to
    ask. `cluster up` measures a booted one and configures from that instead.
    """
    rows = []
    for f in conn.compute.flavors():
        _, _, schedulable = memory_plan(int(f.ram * FLAVOR_MEM_EST_FRAC))
        rows.append((f.name, f.vcpus, f.ram, f.disk, schedulable))
    if not rows:
        raise ClusterError("no flavors visible to this credential")
    rows.sort(key=lambda r: (r[2], r[1]))
    return rows
