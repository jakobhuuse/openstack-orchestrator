"""Deleting this cluster's compute nodes."""

from openstack_orchestrator.utils.cloud import api_retry, existing_nodes, self_id
from openstack_orchestrator.utils.config import CGROUP_CONF, SLURM_CONF
from openstack_orchestrator.utils.console import info
from openstack_orchestrator.utils.slurm import stop_slurmctld, write_hosts_block
from openstack_orchestrator.utils.storage import data_device, write_exports


def deletable_nodes(conn, cluster_name):
    """This cluster's compute nodes, never the head.

    `existing_nodes` already filters on metadata this tool set itself, so the
    head is excluded twice over: it carries no `role=compute`, and its own id is
    dropped here as well.
    """
    me = self_id()
    return [n for n in existing_nodes(conn, cluster_name) if n.id != me]


def forget_slurm_nodes(facts):
    """Take the deleted nodes out of SLURM's world.

    Deleting the instances tells slurmctld nothing. It keeps the NodeName line
    from the last `cluster up`, so `sinfo` goes on listing nodes that no longer
    exist, and every one of them eventually drifts to `down*` for no reason a
    reader can see.

    There is no partial state worth preserving, because `down` removes every
    compute node: the controller is stopped and the config `up` generated is
    removed, which is exactly what a head looks like before its first `up`.
    `cluster up` writes both again. `show_sinfo` already explains that state.
    """
    info("removing the generated slurm.conf and stopping slurmctld")
    # Leave the head in the managed block, so it still resolves itself.
    write_hosts_block([(facts["name"], facts["ip"])])
    stop_slurmctld()
    for path in (SLURM_CONF, CGROUP_CONF):
        path.unlink(missing_ok=True)


def delete_nodes(conn, facts, nodes):
    for n in nodes:
        info(f"deleting {n.name}")
        api_retry(conn.compute.delete_server, n.id)
    info("delete requested for all compute nodes")

    # Drop them from the export now rather than after waiting for the deletes to
    # finish. These addresses go back to the pool and can be handed to another
    # project's instance, which would otherwise inherit rw access to /data. The
    # nodes losing the export early costs nothing: they are being destroyed.
    if data_device():
        write_exports([])

    forget_slurm_nodes(facts)
