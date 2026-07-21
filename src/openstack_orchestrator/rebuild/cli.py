"""cluster rebuild: CLI for replacing specific compute nodes in place."""

from typing import Annotated

import typer

from openstack_orchestrator.utils.cloud import bootstrap
from openstack_orchestrator.utils.config import cluster_name as env_cluster_name
from openstack_orchestrator.utils.console import cluster_error, confirm, error, note, ok
from openstack_orchestrator.utils.slurm import show_sinfo

from .replace import blocking_jobs, replace_nodes, resolve_targets, target_flavors


def rebuild_command(
    nodes: Annotated[
        list[str],
        typer.Argument(
            metavar="NODE...",
            help="nodes to rebuild, by name (slurm-compute-3) or bare index (3)",
        ),
    ],
    yes: Annotated[bool, typer.Option("--yes", help="skip the confirmation prompt")] = False,
    force: Annotated[
        bool, typer.Option("--force", help="rebuild even while jobs run on them")
    ] = False,
) -> None:
    """Delete specific compute nodes and recreate them under the same names.

    Each node keeps its current flavor, so slurm.conf still describes every node
    correctly and does not need rewriting.
    """
    with cluster_error("cluster rebuild"):
        conn, facts, env = bootstrap()
        cluster_name = env_cluster_name(env)
        targets = resolve_targets(conn, cluster_name, nodes)
        flavor_ids = target_flavors(conn, targets)
        live = blocking_jobs(targets)

    if live and not force:
        error(
            f"{len(live)} job(s) are still on these nodes: {' '.join(live)}",
            "Rebuilding kills them. Wait, or `scancel` them.",
            "Pass --force to rebuild anyway.",
        )
        raise typer.Exit(1)

    note(f"About to DELETE and recreate {len(targets)} node(s):")
    for name in targets:
        typer.echo(f"  {name}")
    typer.echo("Their local disks are lost. /data is on the head and is not touched.")
    if not yes:
        confirm("cluster name", cluster_name)

    with cluster_error("cluster rebuild"):
        replace_nodes(conn, facts, cluster_name, targets, flavor_ids)

    ok("done. Current state:")
    show_sinfo()
