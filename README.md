# openstack-orchestrator

[![CI](https://github.com/jakobhuuse/openstack-orchestrator/actions/workflows/ci.yml/badge.svg)](https://github.com/jakobhuuse/openstack-orchestrator/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/jakobhuuse/openstack-orchestrator/graph/badge.svg)](https://codecov.io/gh/jakobhuuse/openstack-orchestrator)
[![Python](https://img.shields.io/badge/python-3.13%2B-3776ab.svg)](https://www.python.org/downloads/)

Stand up and manage a self-managed SLURM cluster on a private OpenStack tenant with **instance/volume-only** access (no Magnum, Heat or Manila), sharing one **Cinder volume** over NFS.

Built for tenants where the OpenStack API is not reachable from outside, only the Horizon dashboard is. You need to create **one head node** by hand in Horizon. Once it is up, it sits on the tenant's internal network, where the API is reachable, and it builds everything else itself through that API from there. Every `cluster` command runs on the head over SSH, never from your own machine, so nothing needs direct API access but the head itself.

The result is one **head** node (slurmctld, NFS server exporting the volume, and wherever you drive your workload from) and N **compute** nodes (slurmd, Apptainer), all sharing `/data` over NFS. It is built for container-based batch workloads, and the shared directories it creates are laid out for a Nextflow driver running on the head, but nothing in the tool is specific to any one pipeline.

`/data` holds:

- `<experiment>/`: one folder per run of your workload, holding its own inputs, results and cache. You launch from in here.
- `work/`: shared scratch and working directory
- `apptainer-cache/`: shared container images
- `tmp/`: `APPTAINER_TMPDIR`, where Apptainer unpacks an image while building a SIF. This is the only temporary scratch the volume holds, because it is the only kind that is gigabytes at a time. Everything smaller keeps using each node's local `/tmp`, so ordinary logins (tmux sockets, editors, `apt`) never touch NFS.
- `.nextflow/`: `NXF_HOME`, for a Nextflow driver on the head.

## Installation

There is no package index. The `cluster` command is installed on the head straight from this GitHub repo, by release tag, over HTTPS, by the launch template, so you normally never run this by hand. The equivalent is:

```bash
uv tool install "git+https://github.com/jakobhuuse/openstack-orchestrator.git@v1.0.0"
```

For development, clone the repo and work from the checkout:

```bash
uv sync
uv run cluster --help
```

## Testing

The suite runs under pytest (see [tests/](tests/)). It needs only the dev dependencies, no cluster.

```bash
uv sync                 # install dev deps (pytest, pytest-cov, ruff)
uv run pytest           # run the tests
uv run pytest --cov     # run with a coverage report
```

## Repository layout

Everything lives under `src/openstack_orchestrator/`. Each subcommand is its own package holding a `cli.py` and the module that does the work, composed by the top-level `cli.py`. A `cli.py` only declares arguments, prompts, and renders results, so the logic beside it stays callable and testable on its own.

| Path                                  | Purpose                                                          |
| ------------------------------------- | ---------------------------------------------------------------- |
| `cli.py`                              | Mounts every subcommand. The `cluster` entry point.              |
| `up/nodes.py`                         | Creating compute nodes and wiring them into SLURM.               |
| `rebuild/replace.py`                  | Replacing specific nodes in place.                               |
| `down/teardown.py`                    | Deleting this cluster's compute nodes.                           |
| `volume/manage.py`                    | Creating, attaching and detaching the `/data` volume.            |
| `status/report.py`, `flavors/listing.py` | Gathering what those commands display.                        |
| `self_update/updater.py`              | Upgrading the orchestrator on the head.                          |
| `head/`                               | Everything about the head itself, before and during its life.    |
| `utils/cloud.py`                      | Everything that talks to the OpenStack API.                      |
| `utils/slurm.py`                      | `slurm.conf`, `/etc/hosts`, `scontrol`, the memory arithmetic.   |
| `utils/storage.py`                    | The `/data` filesystem, mount and NFS export.                    |
| `utils/remote.py`                     | SSH to compute nodes, and the keys that make it work.            |
| `utils/userdata.py`                   | The cloud-config a compute node boots from.                      |
| `config.py`                           | Paths and reading and writing `cluster.env`.                     |
| `utils/console.py`                    | Progress output, and the subprocess helper.                      |
| `errors.py`                           | The one exception the CLI layer renders.                         |

Failures are raised as `ClusterError` rather than exiting, so how an error looks stays the command layer's decision.

`head/` holds the two commands that cannot assume a cluster exists, which is why they are separate console scripts rather than `cluster` subcommands:

| Path                       | Purpose                                                            |
| -------------------------- | ------------------------------------------------------------------ |
| `head/template.py`         | Renders the launch template. Backs `cluster-head-yaml`.            |
| `head/setup.py`            | Runs the bootstrap. Backs `cluster-head-setup`.                    |
| `head/head.yaml.example`   | The tracked launch template, with `CHANGEME` placeholders.         |
| `head/head-setup.sh`       | The bootstrap itself.                                              |

The two non-Python files sit inside the package rather than at the repo root because both are read at runtime by an installed copy that has no checkout to look at.

**Secrets never go in a tracked file.** `head.yaml.example` is tracked and must stay free of real values, which a test enforces. The rendered output goes to stdout, so in the normal flow it never becomes a file at all.

## Prerequisites

- Ubuntu **26.04** cloud image, an SSH keypair, and quota for 1 head + N compute instances, one Cinder volume, one security group.
- An **application credential** with a role that can create servers and volumes.
- Outbound access to **github.com** over 443 from the tenant. The head installs and self-updates from there. Everything else it fetches (uv, apt, Nextflow) is over the same egress, so if those work github.com almost certainly does, but it is worth confirming given a firewalled tenant.

## Deploy

### 1. OpenStack: security group and application credential

_Network → Security Groups → Create_ `slurm-cluster`. Then _Manage Rules → Add Rule_ for each row below. All three are **Ingress** and **IPv4**.

| Rule       | Remote         | Value        | Why                                                                       |
| ---------- | -------------- | ------------ | ------------------------------------------------------------------------- |
| `SSH`      | CIDR           | `0.0.0.0/0`  | Reach the head. See the note below before narrowing this.                 |
| `ALL TCP`  | Security Group | `slurm-cluster` | Slurm (6817/6818 plus ephemeral for `srun`) and NFS (2049) between nodes. |
| `ALL ICMP` | Security Group | `slurm-cluster` | Optional. Lets you `ping` between nodes when debugging.                   |

The head reuses **its own** security groups for every compute node it creates, so the `slurm-cluster`-to-`slurm-cluster` rule is what lets the cluster talk to itself.

Narrow the SSH rule to your own address `/32` if your tenant hands out publicly routable floating IPs.

_Identity → Application Credentials → Create_:

- Give it the **`member`** role. `reader` cannot create servers and the build will fail.
- Set an expiry.
- On the confirmation dialog, click **Download clouds.yaml** (the same one-time screen that shows the secret). It carries the ID and secret, so the generator reads them straight from it and you never copy either by hand. Save it where the SDK looks, `~/.config/openstack/clouds.yaml`, or keep its path for `--clouds-file`.

### 2. Generate the launch template

With that `clouds.yaml` in place (from step 1), render the launch template from it:

```bash
uvx --from "git+https://github.com/jakobhuuse/openstack-orchestrator.git" \
  cluster-head-yaml --copy
```

It reads `auth_url` and the credential from `clouds.yaml`, so nothing is retyped, and it authenticates against Keystone first to check the credential actually carries a role that can create servers and volumes. That check is worth having: a `reader` credential builds a head that boots perfectly and only fails later, at the first `cluster volume create`. Only Keystone is contacted, so this still works on tenants that firewall the rest of the API.

The generated `CLUSTER_PACKAGE` pins the head to the **latest release tag** by default, resolved from the repo at generate time, so you never type a version. Pass `--package` to pin a specific or older release.

Useful flags:

| Flag | Meaning |
|---|---|
| `--cloud NAME` | Which `clouds.yaml` entry to read. Default `openstack`. |
| `--clouds-file PATH` | Read a specific `clouds.yaml`. Default: the SDK's usual search. |
| `--name NAME` | `CLUSTER_NAME`, which also names the compute nodes. Default `slurm`. |
| `--package SPEC` | Override `CLUSTER_PACKAGE`. Defaults to the latest release tag. |
| `-o PATH` | Write to a file instead of stdout. The file holds secrets in cleartext. |
| `-c`, `--copy` | Copy to the clipboard instead of stdout (macOS, Windows, and Linux with `xclip`/`xsel`/`wl-copy`). |
| `--no-verify` | Skip the Keystone check, for generating offline. |

If you keep several `clouds.yaml` files, the SDK uses the first it finds (current dir, then `~/.config/openstack`, then `/etc/openstack`) rather than merging them, so `--clouds-file PATH` is how you point at a specific one. `--cloud NAME` selects an entry within the chosen file, and a wrong name is answered with the list of entries it did find.

Output goes to stdout by default and diagnostics to stderr, so a manual pipe would carry only the template; `--copy` skips the pipe entirely. **There is deliberately no `head.yaml` in the normal flow.** A file holding an application credential that no local program ever reads is a liability with nothing to offset it. `-o` exists for when you want one anyway, and writes it `0600`.

To fill it in by hand instead, [head.yaml.example](src/openstack_orchestrator/head/head.yaml.example) is the same template with `CHANGEME` placeholders.

### 3. OpenStack: launch the head node

_Compute → Instances → Launch Instance_, then one row per tab of the wizard:

| Tab | Set |
|---|---|
| Details | Name: anything, e.g. `slurm-head`. The head discovers its own name. |
| Source | Ubuntu 26.04, and **Create New Volume: No** |
| Flavor | Anything modest. The head runs the NFS server and the controller, not jobs. |
| Networks | Your tenant network |
| Security Groups | `slurm-cluster` |
| Key Pair | Yours |
| Configuration | Paste the generated template into **Customization Script** |

**Create New Volume** defaults to _Yes_, which boots the instance off a new Cinder volume, leaves the flavor's disk unused, and outlives the instance. That volume is **not** `/data`.

Your key pair is propagated to every compute node the head creates, which is how you SSH to them later. Compute node flavors are chosen separately, with `cluster up`.

The head boots and installs itself. **It creates nothing else**. That is deliberate. Those choices are made on the head with the commands below, where you can see what is actually available and get errors immediately, instead of guessing at launch and then reading cloud-init logs to find out what went wrong.

### 4. Build the cluster from the head

Wait for the instance to boot, associate a floating IP, then:

```bash
ssh ubuntu@<head-floating-ip>               # If the connection refuses, wait
cloud-init status --wait                    # head finished installing (may take some time)

cluster flavors                             # memory each flavor leaves for jobs
cluster volume list                         # what volumes already exist?

sudo cluster volume create --size 100       # or reuse an existing one
sudo cluster volume attach slurm-data          # sets up /data and exports it

sudo cluster up --nodes 8 --flavor m1.large # create nodes and wire up SLURM
sudo cluster status
```

Attach the volume before `cluster up`, so `/data` is exported by the time compute nodes first touch it. Compute nodes need no floating IP: the head reaches them on the tenant network.

## `cluster` command reference

Installed on the head as `/usr/local/bin/cluster`. Every command reads its credential from `/etc/cluster/cluster.env`, written from the launch template at launch.

| Command                 | Needs sudo | What it does                                                        |
| ----------------------- | ---------- | ------------------------------------------------------------------- |
| `cluster flavors`       | no         | Flavors and the memory each leaves for jobs                         |
| `cluster volume list`   | no         | Volumes in the project, and which are attachable                    |
| `cluster volume create` | **yes**    | Create a new Cinder volume                                          |
| `cluster volume attach` | **yes**    | Attach a volume, set it up as `/data`, export it                    |
| `cluster up`            | **yes**    | Create or scale compute nodes, then wire up SLURM                   |
| `cluster rebuild`       | **yes**    | Replace specific compute nodes in place                             |
| `cluster status`        | **yes**    | Instances plus `sinfo`                                              |
| `cluster down`          | **yes**    | Delete this cluster's compute nodes                                 |
| `cluster self-update`   | **yes**    | Upgrade the orchestrator on this head                               |
| `cluster rotate-credential` | **yes** | Verify and swap in a new application credential                 |
| `cluster facts`         | no         | Print discovered facts as shell vars (used by `cluster-head-setup`) |

`sudo` is needed by anything that reads `CLUSTER_NAME` from `cluster.env`, which is root-only because it holds the application credential, plus anything that writes system state. `flavors` and `volume list` only talk to the API, so they run as `ubuntu`.

---

### `cluster flavors`

No arguments. Lists every flavor your credential can see, sorted by memory.

```text
NAME               VCPUS   RAM MB  DISK
m1.small               2     4096    10
m1.medium              4     8192    20
m1.large              16    51200    40
```

`RAM MB` is **nominal**, as OpenStack reports it. A booted node reports somewhat less than this, and `cluster up` reserves a further slice for the kernel, slurmd and the NFS client, so what a job can actually request is lower again.

There is deliberately no estimated column. Deriving one means guessing what a node will report and then applying the reservation on top, and printing that would look measured when it is a guess. `cluster up` reads the real figure off a booted node and prints the `RealMemory` and `MemSpecLimit` it configured.

A node must fit the **largest single job** you will submit, or that job pends forever however many nodes you add.

### `cluster volume list`

No arguments.

```text
NAME                          GB  STATUS      ATTACHED TO
slurm-data                      100  available   -               <- attachable
old-results                  500  in-use      slurm-head:/dev/vdb
```

Only `available` volumes can be attached. An `in-use` one must be detached from its current server first.

### `cluster volume detach`

| Argument | Required | Default | Meaning |
|---|---|---|---|
| `NAME` | **yes** | — | Volume to detach (positional) |
| `--yes` | no | off | Skip the confirmation prompt |
| `--force` | no | off | Detach even while SLURM jobs are running |

Unexports `/data`, unmounts it, drops its `fstab` entry, and detaches the volume, leaving it `available`. Use it to swap `/data` onto a different volume:

```bash
sudo cluster volume detach slurm-data
sudo cluster volume attach slurm-data-2
```

Order matters and the command handles it: `nfsd` holds a reference to the filesystem, so unmounting before unexporting fails with "target is busy". If the unmount still fails it reports what is holding `/data` rather than doing a lazy unmount, which would hide the problem instead of fixing it.

It refuses while SLURM jobs are running, since every one of them can be using `/data`. It also removes the `fstab` line, without which the next boot blocks trying to mount a volume that is no longer there. Compute nodes are told to remount afterwards, because their NFS handle goes stale the moment `/data` changes underneath them.

To grow storage you do not need any of this. Extend the volume in place instead: `openstack volume set --size <bigger> slurm-data && sudo xfs_growfs /data`.

### `cluster volume create`

| Argument      | Required | Default               | Meaning                  |
| ------------- | -------- | --------------------- | ------------------------ |
| `--size GB`   | **yes**  | —                     | Volume size in gigabytes |
| `--name NAME` | no       | `<CLUSTER_NAME>-data` | Volume name              |

Creates the volume and waits for it to become `available`. Refuses if the name already exists, rather than making a second volume with a confusingly identical name. It does not attach it.

```bash
sudo cluster volume create --size 100
sudo cluster volume create --size 500 --name 2025-archive
```

### `cluster volume attach`

| Argument         | Required | Default | Meaning                                                  |
| ---------------- | -------- | ------- | -------------------------------------------------------- |
| `NAME`           | **yes**  | —       | Volume to attach (positional)                            |
| `--force-format` | no       | off     | Erase an existing non-xfs filesystem. **Destroys data.** |

Attaches the volume to the head, then makes it `/data`: formats if needed, mounts, creates `work/`, `apptainer-cache/`, `tmp/` and `.nextflow/`, and exports it over NFS to this cluster's compute nodes. `/etc/profile.d/cluster-tmp.sh`, which points `APPTAINER_TMPDIR`, `APPTAINER_CACHEDIR` and `NXF_HOME` into those directories, is written earlier by `cluster-head-setup`: `profile.d` is only read by login shells, so writing it here would not affect the session you are already in.

**The export lists nodes individually,** one `/etc/exports` line per compute node address, rather than exporting to the subnet. The subnet is not a safe stand-in for the cluster: it is shared with other projects and can be very large, so a CIDR export offers read-write `/data` to anything that can route to the head. An address only appears in the export if the instance holding it carries the metadata `cluster up` tags its own nodes with.

The consequence is that the export is exactly as current as the last `cluster up`, `cluster down` or `cluster volume attach`. Those three keep it in sync, and a compute node that appears any other way cannot mount `/data` until one of them runs again.

It also sizes the nfsd thread pool, in `/etc/nfs.conf.d/threads.conf`. The stock 8 threads is the usual reason `/data` feels slow once the whole cluster is on it, since every node's traffic queues behind those 8. If it warns that nfsd is running a different number than configured, `rpc.nfsd` was already up and only reads its config at startup: `sudo systemctl restart nfs-kernel-server` applies it. Compute nodes mount `hard`, so they block and retry across the restart rather than erroring.

**The export is `async`,** meaning `nfsd` acknowledges a write once it is in the head's page cache rather than once it is on the volume. This is a large speedup for the work directory's constant small creates, renames and unlinks, and it is safe as long as nothing irreplaceable is written through the export. Export options only govern how `nfsd` answers its clients, so inputs you rsync to the head and results a driver on the head writes never reach `nfsd` at all: they go straight to local XFS. Everything a compute node writes over NFS is scratch (`work/`, `tmp/`, `apptainer-cache/`) and re-derivable by re-running.

The tradeoff is that a head crash can lose already-acknowledged writes without the client being told. **After a head crash, re-run from scratch rather than resuming**, since a resumed run can reuse a work-directory file that was silently truncated.

**Tuning the thread pool.** `--nfsd-threads` defaults to 128, a starting point sized for the number of clients rather than a derived answer. Threads are cheap to over-provision, since idle ones are sleeping kernel threads blocked on I/O rather than burning CPU, so they do not meaningfully compete with `slurmctld` or a driver process. Under-provisioning just makes requests queue. Check it under real load:

```bash
cat /proc/fs/nfsd/pool_stats   # pool packets-arrived sockets-enqueued threads-woken threads-timedout
```

A `sockets-enqueued` that climbs during a run means requests arrived with no thread free, so raise the count. A large `threads-timedout` with `sockets-enqueued` near zero means there are more threads than the load needs, which is harmless. Ignore the `th` line in `/proc/net/rpc/nfsd`: every field after the thread count has been hardcoded to zero since kernel 2.6.29, so it looks like an idle server no matter how loaded it is.

**It never reformats a volume that holds data:**

| Volume contains                   | Default       | With `--force-format` |
| --------------------------------- | ------------- | --------------------- |
| xfs                               | mounted as-is | —                     |
| nothing                           | `mkfs.xfs`    | —                     |
| ext4 / LVM / LUKS / anything else | **refuses**   | wiped and reformatted |

It finds the device by watching for the one that appears after the attach, so a second volume landing on `/dev/vdc` works, and it mounts by filesystem UUID so a device rename across reboots cannot mount the wrong disk.

### `cluster up`

| Argument              | Required | Default                       | Meaning                                          |
| --------------------- | -------- | ----------------------------- | ------------------------------------------------ |
| `--nodes N`           | **yes**  | —                             | Total compute nodes wanted, not how many to add  |
| `--flavor NAME`       | **yes**  | —                             | Flavor for compute nodes (see `cluster flavors`) |
| `--mem-spec-limit MB` | no       | the fraction below            | Memory reserved per node, as an absolute figure  |
| `--mem-reserve-frac` | no       | `0.10`                        | Fraction of `RealMemory` reserved for the system |
| `--mem-reserve-min MB` | no     | `2048`                        | Floor under the reserved memory, for small flavors |

Creates compute nodes to match the head's own image, network and security groups, waits for them, measures one, then writes `slurm.conf` and `/etc/hosts` and starts the cluster. It also adds the new nodes to the `/data` export, so `up` is what grants them access to shared storage.

`--nodes` is a **target**. It is idempotent and additive: with 4 nodes running, `--nodes 8` creates 4 more. It never deletes, so a lower number creates nothing. Gaps are filled by index, so if you deleted `slurm-compute-2` by hand, the next run recreates that one rather than colliding with `slurm-compute-3`.

The reservation is subtracted from `RealMemory` when scheduling, and covers the kernel, sshd, slurmd and the NFS client. By default it is `--mem-reserve-frac` of `RealMemory` with `--mem-reserve-min` as a floor, so small flavors still keep enough back. `--mem-spec-limit` sets it outright and overrides both.

Raise it if jobs on this cluster are known to use their full allocation and you want more headroom, lower it to squeeze out more schedulable memory.

`RealMemory` is exactly what the measured node reported. Nothing is held back from it, because `MemSpecLimit` is the mechanism Slurm provides for keeping memory out of the scheduler's reach, and applying a second allowance on top would just be capacity given away twice.

`cluster flavors` accepts the same `--mem-reserve-frac` and `--mem-reserve-min`, because its estimate is only meaningful if it assumes what `cluster up` will actually configure. Pass the same values to both if you change them.

```bash
sudo cluster up --nodes 8 --flavor m1.large
sudo cluster up --nodes 12 --flavor m1.large                     # add 4 more
sudo cluster up --nodes 8 --flavor m1.large --mem-spec-limit 6144
```

### `cluster rebuild`

| Argument  | Required | Default | Meaning                                              |
| --------- | -------- | ------- | ---------------------------------------------------- |
| `NODE...` | **yes**  | —       | Nodes to rebuild, by name or bare index (positional) |
| `--yes`   | no       | off     | Skip the confirmation prompt                         |
| `--force` | no       | off     | Rebuild even while jobs are running on them          |

Deletes the named compute nodes and creates replacements under the same names, at the same indices, on the same flavors.

```bash
sudo cluster rebuild slurm-compute-3
sudo cluster rebuild 3 7 11          # bare indices work too
```

This is for a node that is **wedged rather than missing**. `cluster up` cannot help there, because it only fills in indices that are absent, and a broken node is present. Reach for this when a node is `down`/`drain` with a stale munge key, when cloud-init failed partway, or when `/data` will not come back on it.

Each node keeps its current flavor. Rebuilding onto a different one is deliberately not offered: `slurm.conf` carries a single `CPUs`/`RealMemory` line covering every node, so a node on a different flavor would be described by a config that does not match it. Changing flavors is a whole-cluster operation, which is `cluster down` followed by `cluster up`.

It refuses while jobs are running on the targets, since rebuilding kills them. `--force` overrides.

Because a replacement comes up on a **new address**, the rebuild rewrites `/etc/hosts` and the `/data` export for the whole cluster, restarts `slurmctld` (addresses are only resolved at daemon start), and pushes the new `/etc/hosts` to every node. Only the rebuilt nodes get `slurmd` restarted, so jobs on untouched nodes are left alone.

### `cluster status`

No arguments. Prints the head's own placement, the compute nodes with status/IP/flavor, and `sinfo`.

### `cluster down`

| Argument | Required | Default | Meaning                      |
| -------- | ------- | ------- | ---------------------------- |
| `--yes`  | no      | off     | Skip the confirmation prompt |

Deletes only instances tagged `cluster=<CLUSTER_NAME>` **and** `role=compute`, so it can never touch the head or anything it did not create. Lists what it is about to delete and asks you to type the cluster name. `--yes` skips the prompt for scripts.

It then drops the deleted nodes from the `/data` export without waiting for the deletes to finish. Their addresses return to the pool and can be reissued to another project's instance, which would otherwise inherit read-write access to `/data`.

Finally it undoes the rest of what `cluster up` wrote: it clears the managed `/etc/hosts` block back to just the head, stops `slurmctld`, and removes the generated `slurm.conf` and `cgroup.conf`. Deleting the instances tells SLURM nothing on its own, so without this `sinfo` goes on listing nodes that no longer exist. The head is left looking exactly as it did before its first `cluster up`, and the next `up` writes all of it again.

### `cluster self-update`

| Argument           | Required | Default    | Meaning                                            |
| ------------------ | -------- | ---------- | -------------------------------------------------- |
| `--version X.Y.Z`  | no       | latest tag | Install this exact release tag, which is how you roll back |
| `--keep-pin`       | no       | off        | Leave `CLUSTER_PACKAGE` in `cluster.env` unchanged |

Upgrades the orchestrator on the head and reports what moved:

```bash
sudo cluster self-update              # to the newest vX.Y.Z release tag
sudo cluster self-update --version 1.0.0   # roll back to an exact tag
```

Releases are git tags. With no `--version` it finds the highest `vX.Y.Z` tag with `git ls-remote`, no credential needed, and installs that. A pre-release tag like `v2.0.0-rc1` is never chosen automatically, but you can install one with `--version 2.0.0-rc1`.

Only the head runs this package. Compute nodes get munge, slurmd and Apptainer and their supporting packages, so an upgrade needs no draining, touches no running job, and leaves the cluster alone. The next `cluster` you run is the new version.

It updates `CLUSTER_PACKAGE` in `cluster.env` to the git spec at the tag it just installed. That pin is what a re-run of the bootstrap reads, so leaving it stale would mean a later repair quietly reinstalling the old version. `--keep-pin` opts out. The rewrite replaces that one line and preserves the rest of the file, and is done by renaming a temporary file over the original, because `cluster.env` holds the only copy of your application credential.

Every install goes through `uv tool install --force` at the chosen tag rather than `uv tool upgrade`, which only ever moves forward and cannot discover a new git tag. That is what makes both updating and rolling back possible.

If a release changes the head's system configuration, apply it with `sudo cluster-head-setup`, which is idempotent.

### `cluster rotate-credential`

Swaps in a new application credential after you've created a replacement in Horizon:

```bash
sudo cluster rotate-credential --cred-id <id> --cred-secret <secret>
```

It authenticates the new credential against Keystone and checks it carries a write role before writing anything, so a typo or an under-scoped credential is caught here rather than as a confusing failure on the next `cluster` command. It only updates `OS_APP_CRED_ID`/`OS_APP_CRED_SECRET` in `cluster.env`; run `sudo cluster-head-setup` afterward to push the new credential into `clouds.yaml`, the same as any other `cluster.env` change.

### `cluster facts`

No arguments. Prints discovered facts as shell variables, for `head-setup.sh` to `eval`. Useful for debugging what the head thinks it is on.

```text
CLUSTER_SELF_ID=e21b48ef-...
CLUSTER_HEAD_NAME=slurm-head
CLUSTER_HEAD_IP=10.0.0.53
CLUSTER_NETWORK='common-computation-net'
CLUSTER_CIDRS='10.0.0.0/10'
```

## Changing SLURM config

`slurm.conf` lives **only on the head**. Compute nodes run `slurmd --conf-server <head>` and fetch it (configless), so there is no fan-out and no chance of nodes drifting out of sync:

```bash
sudo vim /etc/slurm/slurm.conf
sudo scontrol reconfigure
```

## Running a workload

The cluster is a plain SLURM cluster with Apptainer on every node and a shared `/data`, so anything that submits to SLURM works. Give each run its own folder under `/data` and launch from inside it, not from the home directory:

```text
/data/<experiment>/
    input/                          # staged with rsync from your machine
    results/                        # created by the run
```

Stage inputs with `rsync -av ./mydata/ ubuntu@<head-ip>:/data/<experiment>/input/`, and run under **tmux** so the driver survives SSH disconnects.

For a worked example of a Nextflow pipeline built to run on a cluster like this, see [cell-paint-pipeline](https://github.com/jakobhuuse/cell-paint-pipeline), which ships a `slurm` profile targeting exactly this layout. The head's `/etc/profile.d/cluster-tmp.sh` already points `NXF_HOME` and Apptainer's cache and build scratch at `/data`, and a shared `work/` on `/data` is what lets `nextflow run ... -resume` re-use completed tasks.

## Troubleshooting

### The head

- **No `cluster` command after boot**: the bootstrap never finished. `cloud-init status --long`, then `sudo tail -50 /var/log/cloud-init-output.log`. Most likely it could not install `CLUSTER_PACKAGE`, or `cluster-head-setup` refused because a `CHANGEME` placeholder was still in place, which means the raw `.example` got pasted instead of a generated template.
- **Boot fails installing `CLUSTER_PACKAGE` with a git or network error**: the tenant cannot reach github.com over 443. Check egress from the head, then re-run `sudo bash /usr/local/sbin/cluster-bootstrap.sh`.
- **`cluster` exists but every command fails with 403 / "could not connect"**: the credential is wrong or expired. Note the head boots **fine** with a `reader` credential, because setup only reads. You find out at the first `volume create` or `up`. It needs the `member` role.
- **`cluster facts failed: could not determine this instance's image`**, or `cluster-head-setup` dies with `CLUSTER_HEAD_NAME: unbound variable` right after it: the head was booted from a **volume** rather than its flavor's own disk (Horizon's Source tab, **Create New Volume: Yes**), and that volume's own Cinder metadata does not record the image it came from either. A `vda` the same size as the flavor's disk does not rule this out: Horizon defaults a created volume's size to match the flavor unless you type a different number, so size alone never tells you which case you are in. Every compute node is built to match the head's image, so there has to be one to copy. Relaunch with **Create New Volume: No**.
- **Re-running the head setup**: `sudo cluster-head-setup` is idempotent and is how you recover a head that came up wrong. It will not regenerate the munge key or SSH key if they exist, so it will not orphan running compute nodes.
- **Upgrading the orchestrator on a live head**: `sudo cluster self-update`. Do not reach for `uv tool upgrade` directly: the bootstrap installed the tool into `/opt/uv/tools`, and uv only looks there if `UV_TOOL_DIR` is set, which it is not in a normal shell. `self-update` sets it for you.

### Storage

- **No `/data` on the head**: nothing is attached yet. `cluster volume list`, then `sudo cluster volume attach NAME`. `vda` is always the head's root disk, whether it booted from the flavor's own disk or from a volume (**Create New Volume = Yes**) — either way, it is never `/data`. `/data` only appears once `cluster volume attach` puts it on a second device.
- **`cluster volume attach` refuses: "already holds a ext4 filesystem"**: working as intended. It will not format a volume that has data on it. Mount it by hand to keep it, or pass `--force-format` to erase it.
- **`/data` empty on compute nodes but fine on the head**: the node's address is not in the export. `sudo exportfs -v` on the head lists one line per compute node, and the node's own IP must appear verbatim. If it is missing, the export has fallen behind the cluster: `sudo cluster volume attach NAME` re-runs the setup on an already-attached volume and rewrites the export from the nodes the API reports right now. This is the expected cost of exporting to nodes rather than to the whole subnet, so check it first whenever a node cannot see `/data`.

### SLURM

- **`slurmctld` refuses to start: "read '<other>' from the state files in StateSaveLocation"**: `ClusterName` is derived from `CLUSTER_NAME`, and it changed. Slurm keeps the name it last ran under in `/var/spool/slurmctld/clustername` and refuses to start against a mismatch, because two clusters sharing a `StateSaveLocation` would corrupt it. If the new name is the one you want, drop the stale file and start again: `sudo systemctl stop slurmctld && sudo rm /var/spool/slurmctld/clustername && sudo systemctl start slurmctld`. Queued jobs do not survive this.
- **Nodes `INVAL`, `Reason=Low RealMemory (reported:X < configured:Y)`**: SLURM rejects any node reporting less memory than `slurm.conf` claims. `cluster up` measures a node to avoid this, so you only see it after editing by hand. Set `RealMemory` at or below the reported number, then `sudo scontrol reconfigure`. No fan-out needed: the head holds the only copy.
- **Jobs stuck `PD` forever on healthy idle nodes**: the job asks for more than any node offers. `scontrol show job <id>` shows `Reason=Resources`; compare what it requested against the `RealMemory` and `MemSpecLimit` that `cluster up` printed, or `scontrol show node <name>`. No number of nodes fixes a job that fits on none of them.
- **Getting a shell on a compute node**: from the head, `ssh slurm-compute-3`. No sudo, no agent forwarding, no `-i`. Compute nodes have no floating IP, so this only works from the head, which is also the only place the key lives.
- **A node answers SSH with "Please login as the user ubuntu rather than the user root"**: that node predates the fix below and its copy of *your* key is booby-trapped. Use `ssh slurm-compute-N`, which uses the head's key instead and is unaffected. `cluster up` used to copy `/root/.ssh/authorized_keys` from the head verbatim onto each node's `ubuntu` account, and on an Ubuntu cloud image your key sits in root's file behind a forced command that prints exactly that line and hangs up. Nodes created now get a stripped key. Existing nodes keep the bad entry until rebuilt.
- **`slurmd` never starts on a compute node**: it retries every 15s until the controller answers, so give it a minute. If it persists, `ssh slurm-compute-N` and check `systemctl status slurmd` and `journalctl -u slurmd`.
- **Nodes `down`/`drain`, "Munge decode failed"**: the node's munge key does not match the head's. `chrony` keeps clocks synced, so the usual cause is a node left over from a **previous head**: each head generates its own key. Rebuild the affected ones: `sudo cluster rebuild 3 4`. If every node is affected, `sudo cluster down && sudo cluster up --nodes N --flavor F` is faster.
- **A rebuilt node comes back DOWN and stays there**: `ReturnToService=2` returns a DOWN node to service when it re-registers, but only *with a valid configuration*, so this is a config mismatch rather than a stuck state. Almost always it is the `Low RealMemory` case above. `scontrol show node <name>` gives the reason.
- **A node stuck `drain` rather than `down`**: `ReturnToService` governs DOWN only, so a drained node stays drained no matter what it reports at registration. Clear it with `sudo scontrol update NodeName=<name> State=RESUME`, or rebuild it.

### Containers

- **`apptainer` not found after boot**: it is installed best-effort, and the PPA may lag a fresh Ubuntu release. Install the `.deb` from <https://github.com/apptainer/apptainer/releases>.

## Known Issues

- **Some nodes has been observed to stay `down*` in `sinfo` permanently.** The trailing `*` means slurmctld cannot reach the node at all, not a config mismatch like the `Low RealMemory` case above. This has been observed to be a networking problem on the OpenStack side, not SLURM or munge, and `cluster rebuild <node>` does not fix it since the replacement instance comes up with the same problem. There is nothing to do from the orchestrator or SLURM side. Raise it with whoever manages the OpenStack deployment.

## License

Licensed under the [BSD 3-Clause License](LICENSE). Copyright (c) 2026 Jakob Huuse, SINTEF Industri.
