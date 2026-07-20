"""Progress output and subprocess helpers.

Progress goes to stdout as it happens rather than being returned at the end:
building a cluster takes about fifteen minutes, and silence for that long is
indistinguishable from a hang. Failures are raised as ClusterError instead, so
that how an error looks stays a decision for the cli.py layer.
"""

import subprocess
import sys


def info(msg):
    print(f"==> {msg}", flush=True)


def warn(msg):
    print(f"cluster: warning: {msg}", file=sys.stderr, flush=True)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)
