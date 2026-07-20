"""cluster up: CLI for creating or scaling compute nodes."""

from typing import Annotated

import typer

from openstack_orchestrator.utils import ClusterError
from openstack_orchestrator.utils.cloud import connect, discover
from openstack_orchestrator.utils.config import cluster_name as env_cluster_name
from openstack_orchestrator.utils.config import load_env, require_root
from openstack_orchestrator.utils.slurm import show_sinfo

from . import find_flavor, scale_up


def up_command(
    nodes: Annotated[
        int,
        typer.Option("--nodes", min=1, help="total number of compute nodes wanted"),
    ],
    flavor: Annotated[
        str,
        typer.Option("--flavor", help="OpenStack flavor for compute nodes (see `cluster flavors`)"),
    ],
    mem_spec_limit: Annotated[
        int | None,
        typer.Option(
            "--mem-spec-limit",
            metavar="MB",
            help="memory reserved for system use per node "
            "(default: 10% of RealMemory, minimum 2048)",
        ),
    ] = None,
) -> None:
    """Create or scale compute nodes and wire up SLURM."""
    try:
        require_root()
        env = load_env()
        conn = connect()
        scale_up(
            conn,
            discover(conn),
            env_cluster_name(env),
            nodes,
            find_flavor(conn, flavor),
            mem_spec_limit or env.get("MEM_SPEC_LIMIT"),
        )
    except ClusterError as exception:
        typer.secho(f"cluster up failed: {exception}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exception

    typer.secho("done. Current state:", fg=typer.colors.GREEN)
    show_sinfo()
