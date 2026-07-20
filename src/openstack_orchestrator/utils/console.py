"""Everything the tool says, and the subprocess helper.

Output goes through typer rather than print.
Progress is emitted as it happens rather than returned at the end.
"""

import subprocess

import typer

# Continuation lines sit under the first, so a follow-up sentence reads as part
# of the same message rather than a second one.
INDENT = "  "


def emit(lines, *, prefix="", fg=None, err=False):
    first, *rest = lines or ("",)
    typer.secho(f"{prefix}{first}", fg=fg, err=err)
    for line in rest:
        typer.secho(f"{INDENT}{line}", fg=fg, err=err)


def info(*lines):
    """Progress, on stdout."""
    emit(lines, prefix="==> ")


def note(*lines):
    """Something worth reading but not a problem."""
    emit(lines, fg=typer.colors.YELLOW)


def ok(*lines):
    """The operation finished."""
    emit(lines, fg=typer.colors.GREEN)


def warn(*lines):
    """Something went wrong that did not stop the operation."""
    emit(lines, prefix="warning: ", fg=typer.colors.YELLOW, err=True)


def error(*lines):
    """Something went wrong that did."""
    emit(lines, fg=typer.colors.RED, err=True)


def fail(action, exception):
    """Render a ClusterError under a heading naming what was being attempted."""
    first, *rest = exception.lines or ("",)
    error(f"{action} failed: {first}", *rest)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)
