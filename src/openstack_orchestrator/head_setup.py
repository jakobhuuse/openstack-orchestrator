"""Entry point for `cluster-head-setup`.

The head bootstrap is a shell script, not Python: it is almost entirely apt,
systemd and file installation, and it stays clearest as the shell it is. This
shim only locates the copy that shipped inside the installed package and hands
over to bash, so the head needs no repo checkout.
"""

import os
import sys
from pathlib import Path


def main():
    script = Path(__file__).with_name("head-setup.sh")
    if not script.is_file():
        sys.exit(f"error: head-setup.sh missing from the installed package ({script})")
    os.execvp("bash", ["bash", str(script), *sys.argv[1:]])
