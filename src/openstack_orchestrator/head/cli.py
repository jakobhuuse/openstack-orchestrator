"""head: CLIs for the two commands that exist before a cluster does.

Both are separate console scripts rather than `cluster` subcommands, because
neither can assume a head node: `cluster-head-yaml` runs on your own machine to
produce the template that creates one, and `cluster-head-setup` runs during
cloud-init before anything else is in place.
"""

from pathlib import Path
from typing import Annotated

import typer

from openstack_orchestrator.utils.console import cluster_error, copy_to_clipboard, emit, note

from .setup import run_head_setup
from .template import read_cloud, render_template, verify

setup_app = typer.Typer(
    name="cluster-head-setup",
    add_completion=False,
    rich_markup_mode=None,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)

yaml_app = typer.Typer(
    name="cluster-head-yaml",
    add_completion=False,
    rich_markup_mode=None,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)


@setup_app.command()
def head_setup_command() -> None:
    """Install and configure this head node. Idempotent, so safe to re-run.

    This is how you recover a head that came up wrong. It will not regenerate
    the munge key or SSH key if they exist, so it will not orphan running
    compute nodes.
    """
    with cluster_error("head setup"):
        run_head_setup()


@yaml_app.command()
def head_yaml_command(
    cloud: Annotated[
        str, typer.Option("--cloud", help="clouds.yaml entry to read the credential from")
    ] = "openstack",
    name: Annotated[
        str, typer.Option("--name", help="CLUSTER_NAME, which also names the compute nodes")
    ] = "slurm",
    package: Annotated[
        str | None,
        typer.Option(
            "--package",
            help="override CLUSTER_PACKAGE. Defaults to the latest release tag.",
        ),
    ] = None,
    clouds_file: Annotated[
        Path | None,
        typer.Option(
            "--clouds-file",
            help="path to a specific clouds.yaml. Default: the SDK's usual search "
            "(current dir, then ~/.config/openstack, ...).",
        ),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            help="write to a file instead of stdout. The file holds a secret in cleartext.",
        ),
    ] = None,
    copy: Annotated[
        bool,
        typer.Option(
            "--copy",
            "-c",
            help="copy to the clipboard instead of stdout, without piping to a "
            "platform-specific tool yourself",
        ),
    ] = False,
    no_verify: Annotated[
        bool,
        typer.Option("--no-verify", help="skip the Keystone check (use when offline)"),
    ] = False,
) -> None:
    """Render a head.yaml from your clouds.yaml, ready to paste into Horizon.

    Writes to stdout by default.
    """
    with cluster_error("cluster-head-yaml"):
        auth_url, cred_id, cred_secret = read_cloud(cloud, clouds_file)
        if not no_verify:
            user, project, roles = verify(auth_url, cred_id, cred_secret)
            # Diagnostics on stderr, so a pipe carries only the template.
            emit(
                [
                    f"authenticates as {user} on project {project}",
                    f"roles: {', '.join(roles)}",
                ],
                prefix="==> ",
                err=True,
            )
        text = render_template(auth_url, cred_id, cred_secret, name, package)

        if output:
            output.write_text(text)
            output.chmod(0o600)
            note(f"wrote {output} (mode 0600). It holds a credential: do not commit it.")
        elif copy:
            copy_to_clipboard(text)
            note("copied to the clipboard. It holds a credential: paste it only into Horizon.")
        else:
            typer.echo(text, nl=False)
