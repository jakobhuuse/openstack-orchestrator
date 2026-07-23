"""Everything the tool says goes through utils.console, one line per argument."""

import ast
import pathlib

import pytest

from openstack_orchestrator.errors import ClusterError
from openstack_orchestrator.utils.console import INDENT, fail, info, warn

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "openstack_orchestrator"


def test_cluster_error_keeps_its_lines_separate():
    error = ClusterError("first", "second", "third")
    assert error.lines == ("first", "second", "third")
    assert str(error) == "first\nsecond\nthird"


def test_cluster_error_with_one_line_still_works():
    assert ClusterError("only").lines == ("only",)


def test_fail_indents_continuation_lines(capsys):
    """A follow-up sentence should read as part of the same message."""
    fail("cluster rebuild", ClusterError("what went wrong", "what to do instead"))
    err = capsys.readouterr().err.splitlines()
    assert err[0] == "cluster rebuild failed: what went wrong"
    assert err[1] == f"{INDENT}what to do instead"


def test_warn_goes_to_stderr_and_info_to_stdout(capsys):
    """`cluster-head-yaml` pipes its template to stdout, so this split matters."""
    info("progress")
    warn("a problem")
    captured = capsys.readouterr()
    assert "progress" in captured.out
    assert "progress" not in captured.err
    assert "a problem" in captured.err
    assert "a problem" not in captured.out


@pytest.mark.parametrize("forbidden", ["print(", "typer.secho"])
def test_nothing_outside_console_writes_output_directly(forbidden):
    """Colour codes have to be dropped when output is not a terminal, and click's
    echo is what knows to do that. The head runs these under cloud-init."""
    offenders = [
        f.relative_to(SRC)
        for f in SRC.rglob("*.py")
        if f.name != "console.py" and forbidden in f.read_text()
    ]
    assert not offenders, f"{forbidden} used outside utils/console.py: {offenders}"


MESSAGE_CALLS = {"info", "note", "ok", "warn", "error", "fail", "ClusterError"}


def test_no_message_builds_its_own_newlines():
    """One line per argument, so a missing comma cannot glue two sentences together.

    Checked against the call graph rather than by scanning text, so writing a
    config file, which legitimately needs newlines, is not mistaken for a message.
    """
    offenders = []
    for f in SRC.rglob("*.py"):
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name not in MESSAGE_CALLS:
                continue
            for arg in node.args:
                for piece in ast.walk(arg):
                    if isinstance(piece, ast.Constant) and isinstance(piece.value, str):
                        if "\n" in piece.value:
                            offenders.append(f"{f.relative_to(SRC)}:{node.lineno} ({name})")
    assert not offenders, f"hand-built multi-line message: {sorted(set(offenders))}"
