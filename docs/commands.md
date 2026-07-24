# `cluster` command reference

Back to [README](../README.md). New to this tool? Start with [Deploy](deploy.md).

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

## `cluster flavors`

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

## `cluster volume list`

No arguments.

```text
NAME                          GB  STATUS      ATTACHED TO
slurm-data                      100  available   -               <- attachable
old-results                  500  in-use      slurm-head:/dev/vdb
```

Only `available` volumes can be attached. An `in-use` one must be detached from its current server first.

## `cluster volume detach`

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

## `cluster volume create`

| Argument      | Required | Default               | Meaning                  |
| ------------- | -------- | --------------------- | ------------------------ |
| `--size GB`   | **yes**  | —                     | Volume size in gigabytes |
| `--name NAME` | no       | `<CLUSTER_NAME>-data` | Volume name              |

Creates the volume and waits for it to become `available`. Refuses if the name already exists, rather than making a second volume with a confusingly identical name. It does not attach it.

```bash
sudo cluster volume create --size 100
sudo cluster volume create --size 500 --name 2025-archive
```

## `cluster volume attach`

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

## `cluster up`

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

## `cluster rebuild`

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

## `cluster status`

No arguments. Prints the head's own placement, the compute nodes with status/IP/flavor, and `sinfo`.

## `cluster down`

| Argument | Required | Default | Meaning                      |
| -------- | ------- | ------- | ---------------------------- |
| `--yes`  | no      | off     | Skip the confirmation prompt |

Deletes only instances tagged `cluster=<CLUSTER_NAME>` **and** `role=compute`, so it can never touch the head or anything it did not create. Lists what it is about to delete and asks you to type the cluster name. `--yes` skips the prompt for scripts.

It then drops the deleted nodes from the `/data` export without waiting for the deletes to finish. Their addresses return to the pool and can be reissued to another project's instance, which would otherwise inherit read-write access to `/data`.

Finally it undoes the rest of what `cluster up` wrote: it clears the managed `/etc/hosts` block back to just the head, stops `slurmctld`, and removes the generated `slurm.conf` and `cgroup.conf`. Deleting the instances tells SLURM nothing on its own, so without this `sinfo` goes on listing nodes that no longer exist. The head is left looking exactly as it did before its first `cluster up`, and the next `up` writes all of it again.

## `cluster self-update`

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

## `cluster rotate-credential`

Swaps in a new application credential after you've created a replacement in Horizon:

```bash
sudo cluster rotate-credential --cred-id <id> --cred-secret <secret>
```

It authenticates the new credential against Keystone and checks it carries a write role before writing anything, so a typo or an under-scoped credential is caught here rather than as a confusing failure on the next `cluster` command. It only updates `OS_APP_CRED_ID`/`OS_APP_CRED_SECRET` in `cluster.env`; run `sudo cluster-head-setup` afterward to push the new credential into `clouds.yaml`, the same as any other `cluster.env` change.

## `cluster facts`

No arguments. Prints discovered facts as shell variables, for `head-setup.sh` to `eval`. Useful for debugging what the head thinks it is on.

```text
CLUSTER_SELF_ID=e21b48ef-...
CLUSTER_HEAD_NAME=slurm-head
CLUSTER_HEAD_IP=10.0.0.53
CLUSTER_NETWORK='common-computation-net'
CLUSTER_CIDRS='10.0.0.0/10'
```
