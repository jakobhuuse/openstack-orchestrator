"""Everything the tool says, and the subprocess helper.

Output goes through typer rather than print.
Progress is emitted as it happens rather than returned at the end.
"""

import subprocess
from contextlib import contextmanager

import typer

from openstack_orchestrator.utils.errors import ClusterError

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


@contextmanager
def cluster_error(action):
    """Catch a ClusterError raised inside the block, print it, and exit 1.

    Every command wraps its business logic in this, so the failure mode is
    identical everywhere: one line naming what was being attempted, followed by
    the error's own explanation. Only ClusterError is caught here; it is what
    logic modules raise deliberately, and anything else is a real bug that
    should keep its traceback.
    """
    try:
        yield
    except ClusterError as exception:
        fail(action, exception)
        raise typer.Exit(1) from exception


def confirm(label, value):
    """Ask the operator to type `value` back, or exit if it does not match.

    Guards a destructive command: the prompt names what has to be typed and
    the value it must equal, so a mismatch (including an empty answer) aborts
    rather than assuming consent. `default=""` is what lets a bare Enter through
    as a (failing) empty string instead of click re-prompting forever;
    `show_default=False` is what stops click then printing that default as a
    trailing empty `[]` on the prompt.
    """
    typed = typer.prompt(f"Type the {label} ({value}) to confirm", default="", show_default=False)
    if typed.strip() != value:
        error("confirmation did not match, nothing done")
        raise typer.Exit(1)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)
