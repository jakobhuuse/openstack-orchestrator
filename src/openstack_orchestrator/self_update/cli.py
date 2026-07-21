"""cluster self-update: CLI for upgrading the orchestrator on this head."""

from typing import Annotated

import typer

from openstack_orchestrator.utils.config import require_root
from openstack_orchestrator.utils.console import cluster_error, ok

from .updater import pinned_tag, record_pin, upgrade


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
    with cluster_error("self-update"):
        require_root()
        before = pinned_tag()
        tag, output = upgrade(version)
        if not keep_pin:
            record_pin(tag)

    if output:
        typer.echo(output)

    if tag == before:
        ok(f"already on {tag}, nothing changed")
        return

    ok(f"{before} -> {tag}")
    typer.echo(
        "The next `cluster` you run is the new version. If this release changed "
        "the head's\nsystem configuration, apply it with: sudo cluster-head-setup"
    )
