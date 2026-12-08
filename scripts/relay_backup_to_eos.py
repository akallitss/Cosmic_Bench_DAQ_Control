#!/usr/bin/env python3
"""
EOS backup RELAY for when the DAQ machine (rays) has no outbound network.

Runs on a machine that can reach BOTH rays (ssh, e.g. via the daplxa jump host)
and CERN EOS (xrootd + a CERN Kerberos ticket). Each file is streamed
    ssh rays 'cat file'  |  xrdcp - root://eospublic.cern.ch//eos/.../file
so nothing is stored on the relay machine. Same EOS layout as backup_watcher.py:
    <EOS_DIR>/Run/<run>/<subrun>/...   and   <EOS_DIR>/pedestals/<ped_run>/...
(dream_run/ scratch is never copied). Runs newest first; files modified in the
last STABLE_MIN minutes are skipped (still being written) and picked up later.
A file is (re)copied when it is missing on EOS or its size differs.

Usage (on the relay machine, with a valid ticket: kinit -r 7d akallits@CERN.CH):
    python3 scripts/relay_backup_to_eos.py [--once] [--runs RUN ...]
Log lines: "COPY", "DONE pass", "ALERT ..." (for a monitor to grep).
"""
import argparse
import os
import shlex
import subprocess
import sys
import time
from datetime import datetime

RAYS = 'rays_daplxa'
SRC = '/mnt/cosmic_data/P2'
EOS_DIR = '/eos/experiment/ntof/data/x17/p2_sps_july/Cosmic_TB_data/P2'
XROOTD = 'root://eospublic.cern.ch'
XRD_BIN = os.path.expanduser('~/miniconda3/envs/xrootd/bin')
STABLE_MIN = 3
PASS_INTERVAL = 300
PASS_MAX_S = 900   # after this, a pass stops working on older runs and restarts at the newest run
KINIT_INTERVAL = 3600


# Two Kerberos identities live in the KCM collection at once: CEA (ssh to rays via the
# daplxa jump host) and CERN (xrootd to EOS). Only one is the "default", so each
# subprocess is pointed at the right cache explicitly.
CEA_REALM, CERN_REALM = '@EXTRA.CEA.FR', '@CERN.CH'


def ccache(realm):
    """Cache name holding a principal of this realm (from klist -l), or None."""
    r = subprocess.run(['klist', '-l'], capture_output=True, text=True)
    for line in r.stdout.splitlines()[2:]:
        p = line.split()
        if len(p) >= 2 and p[0].endswith(realm) and '(Expired)' not in line:
            return p[1]
    return None


def env_for(realm):
    env = dict(os.environ)
    c = ccache(realm)
    if c:
        env['KRB5CCNAME'] = c
    return env


def log(msg):
    print(f'{datetime.now():%Y-%m-%d %H:%M:%S} {msg}', flush=True)


def rays(cmd, timeout=600):
    r = subprocess.run(['ssh', '-o', 'BatchMode=yes', RAYS, cmd], capture_output=True, text=True, timeout=timeout,
                       env=env_for(CEA_REALM))
    if r.returncode != 0:
        raise RuntimeError(f'ssh rays failed ({r.returncode}): {r.stderr.strip()[:200]}')
    return r.stdout


def list_rays_files(subdirs):
    """{relpath under SRC: (size, mtime)} for regular files under the given SRC subdirs."""
    paths = ' '.join(shlex.quote(f'{SRC}/{d}') for d in subdirs)
    out = rays(f'find {paths} -type f ! -name ".*.part" -printf "%s %T@ %p\\n" 2>/dev/null', timeout=900)
    files = {}
    for line in out.splitlines():
        parts = line.split(' ', 2)
        if len(parts) == 3 and parts[2].startswith(SRC + '/'):
            files[parts[2][len(SRC) + 1:]] = (int(parts[0]), float(parts[1]))
    return files


def eos_sizes(rel_dir):
    """{relpath under EOS_DIR: size} for files under EOS_DIR/rel_dir (empty if absent)."""
    base = f'{EOS_DIR}/{rel_dir}'
    r = subprocess.run([f'{XRD_BIN}/xrdfs', XROOTD, 'ls', '-l', '-R', base], capture_output=True, text=True,
                       env=env_for(CERN_REALM))
    sizes = {}
    if r.returncode != 0:
        return sizes
    for line in r.stdout.splitlines():
        p = line.split()
        if len(p) >= 7 and not p[0].startswith('d'):
            try:
                sizes[p[-1][len(EOS_DIR) + 1:]] = int(p[3])
            except ValueError:
                pass
    return sizes


def copy_file(rel, size):
    src = shlex.quote(f'{SRC}/{rel}')
    url = f'{XROOTD}//{EOS_DIR}/{rel}'
    with subprocess.Popen(['ssh', '-o', 'BatchMode=yes', RAYS, f'ionice -c3 nice -n 19 cat {src}'], env=env_for(CEA_REALM),
                          stdout=subprocess.PIPE) as cat:
        x = subprocess.run([f'{XRD_BIN}/xrdcp', '-f', '-p', '-s', '-', url], stdin=cat.stdout, env=env_for(CERN_REALM),
                           capture_output=True, text=True)
        cat.stdout.close()
        cat.wait()
    if x.returncode != 0 or cat.returncode != 0:
        log(f'ALERT copy failed {rel}: ssh={cat.returncode} xrdcp={x.returncode} {x.stderr.strip()[:200]}')
        return False
    got = eos_sizes(os.path.dirname(rel)).get(rel)
    if got != size:
        log(f'ALERT size mismatch after copy {rel}: local {size} vs EOS {got}')
        return False
    return True


def one_pass(only_runs):
    top = rays(f'ls -1t {SRC}/Run; echo ===; ls -1t {SRC}/pedestals').split('===')
    runs = [r for r in top[0].split() if not only_runs or r in only_runs]
    peds = [p for p in top[1].split() if p.startswith('pedestals_')]
    groups = [f'Run/{r}' for r in runs] + ([f'pedestals/{p}' for p in peds] if not only_runs else [])
    now = time.time()
    n_copied = n_failed = 0
    bytes_copied = 0
    t_pass = time.time()
    for i, g in enumerate(groups):  # newest run first
        if i > 0 and time.time() - t_pass > PASS_MAX_S:
            log(f'pass time limit reached at {g} — back to the newest run first')
            break
        files = list_rays_files([g])
        remote = eos_sizes(g)
        todo = sorted(rel for rel, (s, mt) in files.items()
                      if remote.get(rel) != s and now - mt > 60 * STABLE_MIN)
        for rel in todo:
            if i > 0 and time.time() - t_pass > PASS_MAX_S:
                break
            size = files[rel][0]
            t0 = time.time()
            if copy_file(rel, size):
                n_copied += 1
                bytes_copied += size
                dt = max(time.time() - t0, 1e-3)
                log(f'COPY {rel} {size / 1e6:.1f} MB {size / 1e6 / dt:.1f} MB/s')
            else:
                n_failed += 1
    log(f'DONE pass: {n_copied} copied ({bytes_copied / 1e9:.2f} GB), {n_failed} failed, {len(groups)} dirs checked')
    return n_failed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--once', action='store_true')
    ap.add_argument('--runs', nargs='*', default=None, help='only these Run/ names (default: all + pedestals)')
    args = ap.parse_args()
    log(f'relay start: {RAYS}:{SRC} -> {XROOTD}//{EOS_DIR}')
    last_kinit = 0
    while True:
        if time.time() - last_kinit > KINIT_INTERVAL:
            for realm, user in ((CERN_REALM, 'akallits@CERN.CH'), (CEA_REALM, 'ak271430@EXTRA.CEA.FR')):
                c = ccache(realm)
                if c:
                    subprocess.run(['kinit', '-R', '-c', c], capture_output=True)
                if not c or subprocess.run(['klist', '-s', '-c', c]).returncode != 0:
                    log(f'ALERT no valid {realm[1:]} Kerberos ticket — run in a terminal: kinit -r 7d {user}')
            last_kinit = time.time()
        t0 = time.time()
        try:
            one_pass(set(args.runs) if args.runs else None)
        except Exception as e:
            log(f'ALERT pass failed: {e}')
        if args.once:
            break
        if time.time() - t0 < PASS_MAX_S:  # short pass = caught up: wait; long pass = more backlog: go on
            time.sleep(PASS_INTERVAL)


if __name__ == '__main__':
    sys.exit(main())
