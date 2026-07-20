"""Reaching compute nodes over SSH, and the keys that make it possible."""

import base64
import re
import subprocess
import time
from pathlib import Path

from openstack_orchestrator.utils.config import HEAD_KEY
from openstack_orchestrator.utils.errors import ClusterError

SSH_OPTS = [
    "-o",
    "StrictHostKeyChecking=no",
    "-o",
    "UserKnownHostsFile=/dev/null",
    "-o",
    "LogLevel=ERROR",
    "-o",
    "ConnectTimeout=10",
    "-o",
    "BatchMode=yes",
]

AUTH_KEY_RE = re.compile(
    r"(?:^|\s)"
    r"(ssh-(?:rsa|dss|ed25519)"
    r"|ecdsa-sha2-nistp(?:256|384|521)"
    r"|sk-ssh-ed25519@openssh\.com"
    r"|sk-ecdsa-sha2-nistp256@openssh\.com)"
    r"\s+(AAAA[A-Za-z0-9+/]+={0,3})"
)


def head_pubkey():
    pub = HEAD_KEY.with_suffix(".pub")
    if not pub.exists():
        raise ClusterError(f"{pub} missing. Run head-setup.sh first.")
    return pub.read_text().strip()


def bare_pubkey(line):
    """
    Reduce an authorized_keys line to "<type> <base64>", or None if it holds no key.
    """
    m = AUTH_KEY_RE.search(line)
    return f"{m.group(1)} {m.group(2)}" if m else None


def operator_pubkeys():
    """Whatever keys can already reach the head, so they also reach compute nodes."""
    keys = []
    for path in (
        Path("/home/ubuntu/.ssh/authorized_keys"),
        Path("/root/.ssh/authorized_keys"),
    ):
        if path.exists():
            for line in path.read_text().splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                key = bare_pubkey(line)
                if key:
                    keys.append(key)
    return keys


def ssh(ip, cmd, timeout=30):
    return subprocess.run(
        ["ssh", "-i", str(HEAD_KEY), *SSH_OPTS, f"ubuntu@{ip}", cmd],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def wait_for_ssh(ip, deadline):
    while time.time() < deadline:
        r = ssh(ip, "true", timeout=15)
        if r.returncode == 0:
            return True
        time.sleep(5)
    return False


def measure_memory(ip):
    """Ask a real node how much memory it actually has."""
    r = ssh(ip, "awk '/^MemTotal:/{print int($2/1024)}' /proc/meminfo")
    if r.returncode != 0 or not r.stdout.strip().isdigit():
        return None
    return int(r.stdout.strip())


def push_hosts(ip, restart_slurmd):
    """Copy the head's /etc/hosts to a node, so names resolve cluster-wide."""
    payload = base64.b64encode(Path("/etc/hosts").read_text().encode()).decode()
    cmd = f"echo {payload} | base64 -d | sudo tee /etc/hosts >/dev/null"
    if restart_slurmd:
        cmd += " && sudo systemctl restart slurmd"
    ssh(ip, cmd, timeout=60)
