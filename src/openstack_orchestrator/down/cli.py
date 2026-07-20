"""cluster down: CLI for deleting this cluster's compute nodes."""

from typing import Annotated

import typer

from openstack_orchestrator.utils import ClusterError
from openstack_orchestrator.utils.cloud import connect, discover
from openstack_orchestrator.utils.config import cluster_name as env_cluster_name
from openstack_orchestrator.utils.config import load_env, require_root
from openstack_orchestrator.utils.console import error, fail, note, ok
from openstack_orchestrator.utils.slurm import show_sinfo

from . import deletable_nodes, delete_nodes


def down_command(
    yes: Annotated[bool, typer.Option("--yes", help="skip the confirmation prompt")] = False,
) -> None:
    """Delete this cluster's compute nodes."""
    try:
        require_root()
        cluster_name = env_cluster_name(load_env())
        conn = connect()
        facts = discover(conn)
        nodes = deletable_nodes(conn, cluster_name)
    except ClusterError as exception:
        fail("cluster down", exception)
        raise typer.Exit(1) from exception

    if not nodes:
        note(f"no compute nodes tagged cluster={cluster_name}")
        return

    note(f"About to DELETE {len(nodes)} instances tagged cluster={cluster_name}:")
    for n in nodes:
        typer.echo(f"  {n.name}")
    typer.echo("The head node is not affected.")
    if not yes:
        typed = typer.prompt(f"Type the cluster name ({cluster_name}) to confirm", default="")
        if typed.strip() != cluster_name:
            error("confirmation did not match, nothing deleted")
            raise typer.Exit(1)

    try:
        delete_nodes(conn, facts, nodes)
    except ClusterError as exception:
        fail("cluster down", exception)
        raise typer.Exit(1) from exception

    ok("done. Current state:")
    show_sinfo()
