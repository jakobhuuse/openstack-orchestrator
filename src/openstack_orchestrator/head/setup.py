"""Running the head node's bootstrap script.

The bootstrap is a shell script, not Python: it is almost entirely apt, systemd
and file installation, and it stays clearest as the shell it is. This only
locates the copy that shipped inside the installed package and hands over to
bash, so the head needs no repo checkout.
"""

import os
from pathlib import Path

from openstack_orchestrator.utils.errors import ClusterError

SCRIPT = "head-setup.sh"


def script_path():
    path = Path(__file__).with_name(SCRIPT)
    if not path.is_file():
        raise ClusterError(f"{SCRIPT} missing from the installed package ({path})")
    return path


def run_head_setup():
    """Replace this process with the bootstrap script.

    exec rather than a subprocess: the script is the rest of the work, and
    handing over the process means its exit status and output are the command's
    own rather than something to be forwarded.
    """
    os.execvp("bash", ["bash", str(script_path())])
