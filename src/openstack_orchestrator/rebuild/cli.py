"""cluster rebuild: CLI for replacing specific compute nodes in place."""

from typing import Annotated

import typer

from openstack_orchestrator.utils import ClusterError
from openstack_orchestrator.utils.cloud import connect, discover
from openstack_orchestrator.utils.config import cluster_name as env_cluster_name
from openstack_orchestrator.utils.config import load_env, require_root
from openstack_orchestrator.utils.slurm import show_sinfo

from . import blocking_jobs, replace_nodes, resolve_targets, target_flavors


def rebuild_command(
    nodes: Annotated[
        list[str],
        typer.Argument(
            metavar="NODE...",
            help="nodes to rebuild, by name (cp-compute-3) or bare index (3)",
        ),
    ],
    yes: Annotated[bool, typer.Option("--yes", help="skip the confirmation prompt")] = False,
    force: Annotated[
        bool, typer.Option("--force", help="rebuild even while jobs run on them")
    ] = False,
) -> None:
    """Delete specific compute nodes and recreate them under the same names.

    For a node that is wedged rather than missing: a stale munge key, a broken
    cloud-init, a filesystem that will not come back. `cluster up` cannot help,
    because it only ever fills in indices that are absent, and a broken node is
    present. This removes it and puts an identical one back at the same index.

    Each node keeps its current flavor, so slurm.conf still describes every node
    correctly and does not need rewriting.
    """
    try:
        require_root()
        cluster_name = env_cluster_name(load_env())
        conn = connect()
        facts = discover(conn)
        targets = resolve_targets(conn, cluster_name, nodes)
        flavor_ids = target_flavors(conn, targets)
        live = blocking_jobs(targets)
    except ClusterError as exception:
        typer.secho(f"cluster rebuild failed: {exception}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exception

    if live and not force:
        typer.secho(
            f"{len(live)} job(s) are still on these nodes: {' '.join(live)}\n"
            f"Rebuilding kills them. Wait, or `scancel` them.\n"
            f"Pass --force to rebuild anyway.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(1)

    typer.secho(f"About to DELETE and recreate {len(targets)} node(s):", fg=typer.colors.YELLOW)
    for name in targets:
        typer.echo(f"  {name}")
    typer.echo("Their local disks are lost. /data is on the head and is not touched.")
    if not yes:
        typed = typer.prompt(f"Type the cluster name ({cluster_name}) to confirm", default="")
        if typed.strip() != cluster_name:
            typer.secho("confirmation did not match, nothing done", fg=typer.colors.RED)
            raise typer.Exit(1)

    try:
        replace_nodes(conn, facts, cluster_name, targets, flavor_ids)
    except ClusterError as exception:
        typer.secho(f"cluster rebuild failed: {exception}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exception

    typer.secho("done. Current state:", fg=typer.colors.GREEN)
    show_sinfo()
