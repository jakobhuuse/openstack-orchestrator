"""cluster rotate-credential: CLI for swapping the head's application credential."""

from typing import Annotated

import typer

from openstack_orchestrator.utils.config import require_root
from openstack_orchestrator.utils.console import cluster_error, emit, ok

from .rotate import rotate_credential


def rotate_credential_command(
    cred_id: Annotated[str, typer.Option("--cred-id", help="the new application credential's ID")],
    cred_secret: Annotated[
        str, typer.Option("--cred-secret", help="the new application credential's secret")
    ],
) -> None:
    """
    Verify a new application credential and swap it into cluster.env.

    Leaves the old credential's clouds.yaml files in place.
    """
    with cluster_error("rotate-credential"):
        require_root()
        user, project, roles = rotate_credential(cred_id, cred_secret)

    emit(
        [f"authenticates as {user} on project {project}", f"roles: {', '.join(roles)}"],
        prefix="==> ",
    )
    ok("cluster.env updated")
    typer.echo("Apply it with: sudo cluster-head-setup")
