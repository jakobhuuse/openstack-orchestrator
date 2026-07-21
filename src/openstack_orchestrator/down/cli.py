"""cluster down: CLI for deleting this cluster's compute nodes."""

from typing import Annotated

import typer

from openstack_orchestrator.utils.cloud import bootstrap
from openstack_orchestrator.utils.config import cluster_name as env_cluster_name
from openstack_orchestrator.utils.console import cluster_error, confirm, note, ok
from openstack_orchestrator.utils.slurm import show_sinfo

from .teardown import deletable_nodes, delete_nodes


def down_command(
    yes: Annotated[bool, typer.Option("--yes", help="skip the confirmation prompt")] = False,
) -> None:
    """Delete this cluster's compute nodes."""
    with cluster_error("cluster down"):
        conn, facts, env = bootstrap()
        cluster_name = env_cluster_name(env)
        nodes = deletable_nodes(conn, cluster_name)

    if not nodes:
        note(f"no compute nodes tagged cluster={cluster_name}")
        return

    note(f"About to DELETE {len(nodes)} instances tagged cluster={cluster_name}:")
    for n in nodes:
        typer.echo(f"  {n.name}")
    typer.echo("The head node is not affected.")
    if not yes:
        confirm("cluster name", cluster_name)

    with cluster_error("cluster down"):
        delete_nodes(conn, facts, nodes)

    ok("done. Current state:")
    show_sinfo()
