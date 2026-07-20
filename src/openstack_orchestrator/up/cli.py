"""cluster up: CLI for creating or scaling compute nodes."""

from typing import Annotated

import typer

from openstack_orchestrator.utils import ClusterError
from openstack_orchestrator.utils.cloud import connect, discover
from openstack_orchestrator.utils.config import cluster_name as env_cluster_name
from openstack_orchestrator.utils.config import load_env, require_root
from openstack_orchestrator.utils.console import fail, ok
from openstack_orchestrator.utils.slurm import show_sinfo

from . import find_flavor, scale_up

DEFAULT_MEM_RESERVE_FRAC = 0.10
DEFAULT_MEM_RESERVE_MIN_MB = 2048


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
            help="memory reserved for system use per node, as an absolute figure. "
            "Overrides the fraction below.",
        ),
    ] = None,
    mem_reserve_frac: Annotated[
        float,
        typer.Option(
            "--mem-reserve-frac",
            min=0.0,
            max=1.0,
            help="fraction of RealMemory reserved for system use",
        ),
    ] = DEFAULT_MEM_RESERVE_FRAC,
    mem_reserve_min: Annotated[
        int,
        typer.Option(
            "--mem-reserve-min",
            metavar="MB",
            min=0,
            help="floor under the reserved memory, for small flavors",
        ),
    ] = DEFAULT_MEM_RESERVE_MIN_MB,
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
            reserve_mb=mem_spec_limit or env.get("MEM_SPEC_LIMIT"),
            reserve_frac=mem_reserve_frac,
            reserve_min_mb=mem_reserve_min,
        )
    except ClusterError as exception:
        fail("cluster up", exception)
        raise typer.Exit(1) from exception

    ok("done. Current state:")
    show_sinfo()
