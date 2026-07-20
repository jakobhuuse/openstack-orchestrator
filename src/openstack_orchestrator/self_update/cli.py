"""cluster self-update: CLI for upgrading the orchestrator on this head."""

from typing import Annotated

import typer

from openstack_orchestrator.utils import ClusterError
from openstack_orchestrator.utils.config import require_root

from . import installed_version, record_pin, running_version, upgrade


def self_update_command(
    version: Annotated[
        str | None,
        typer.Option(
            "--version",
            metavar="X.Y.Z",
            help="install this exact version instead of the latest, to roll back",
        ),
    ] = None,
    keep_pin: Annotated[
        bool,
        typer.Option("--keep-pin", help="leave CLUSTER_PACKAGE in cluster.env unchanged"),
    ] = False,
) -> None:
    """Upgrade the orchestrator on this head node.

    Only the head runs this package, so nothing needs draining and no compute
    node is affected. Rolling back is `--version` with an older release.
    """
    try:
        require_root()
        before = running_version()
        output = upgrade(version)
        after = installed_version()
        if not keep_pin and after != "unknown":
            record_pin(after)
    except ClusterError as exception:
        typer.secho(f"self-update failed: {exception}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exception

    if output:
        typer.echo(output)

    if after == before:
        typer.secho(f"already on {after}, nothing changed", fg=typer.colors.GREEN)
        return

    typer.secho(f"{before} -> {after}", fg=typer.colors.GREEN)
    typer.echo(
        "The next `cluster` you run is the new version. If this release changed "
        "the head's\nsystem configuration, apply it with: sudo cluster-head-setup"
    )
