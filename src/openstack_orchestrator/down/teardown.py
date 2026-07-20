"""Deleting this cluster's compute nodes."""

from openstack_orchestrator.utils.cloud import existing_nodes, self_id
from openstack_orchestrator.utils.console import info
from openstack_orchestrator.utils.storage import data_device, write_exports


def deletable_nodes(conn, cluster_name):
    """This cluster's compute nodes, never the head.

    `existing_nodes` already filters on metadata this tool set itself, so the
    head is excluded twice over: it carries no `role=compute`, and its own id is
    dropped here as well.
    """
    me = self_id()
    return [n for n in existing_nodes(conn, cluster_name) if n.id != me]


def delete_nodes(conn, nodes):
    for n in nodes:
        info(f"deleting {n.name}")
        conn.compute.delete_server(n.id)
    info("delete requested for all compute nodes")

    # Drop them from the export now rather than after waiting for the deletes to
    # finish. These addresses go back to the pool and can be handed to another
    # project's instance, which would otherwise inherit rw access to /data. The
    # nodes losing the export early costs nothing: they are being destroyed.
    if data_device():
        write_exports([])
