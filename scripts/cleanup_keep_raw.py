#!/usr/bin/env python3
"""
Free disk space on the cosmic bench data disk while keeping everything needed to
reprocess: the raw FDFs (and the rest of raw_daq_data/), run_config.json,
hv_monitor.csv, logs and pedestals.

What it removes (only with --delete; the default is a dry run that prints sizes):
  A) dream_run/<run>/... scratch: the copy_on_fly duplicate of
     Run/<run>/<subrun>/raw_daq_data/. A file is removed only when the same file
     name with the same size exists under Run/<run>/<subrun>/raw_daq_data/.
     Small config/log files missing there are copied into raw_daq_data first.
     If ANY non-trivial FDF in a run's scratch has no matching copy in Run/, the
     whole scratch of that run is KEPT and reported.
  B) Derived products inside Run/<run>/<subrun>/: decoded_root, hits_root,
     combined_hits_root, m3_tracking_root, filtered_root. Only for sub-runs whose
     raw_daq_data still holds at least one non-empty data FDF (so nothing is lost
     for good); sub-runs without raw FDFs are skipped and reported.

Safety: runs touched in the last --active-minutes (default 60) are skipped (a run
may be live); --exclude skips runs by name. With --delete a manifest of every
removed path is written to <base>/DELETED_manifest_keep_raw_<date>.txt first.

Usage (on rays):
  python scripts/cleanup_keep_raw.py                     # dry run, /mnt/cosmic_data/P2
  python scripts/cleanup_keep_raw.py --delete            # really delete
  python scripts/cleanup_keep_raw.py --exclude RUN1 RUN2 # keep some runs untouched
"""

import argparse
import os
import shutil
import sys
import time
from datetime import datetime

DERIVED_DIRS = ['decoded_root', 'hits_root', 'combined_hits_root', 'm3_tracking_root', 'filtered_root']
RAW_DIR = 'raw_daq_data'
SMALL_AUX_EXT = ('.prg', '.cfg', '.cfg_cpy', '.par', '.log', '.txt', '.json', '.csv')
TRIVIAL_FDF_BYTES = 100 * 1024  # 0-byte retries / header-only (~38 KB) files from DAQ hangs


def gb(n):
    return f'{n / 1024 ** 3:8.2f} GB'


def tree_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def newest_mtime(path):
    newest = 0.0
    for root, dirs, files in os.walk(path):
        for name in dirs + files:
            try:
                newest = max(newest, os.lstat(os.path.join(root, name)).st_mtime)
            except OSError:
                pass
    return newest


def raw_index(run_dir):
    """{file name: set of sizes} for every file under Run/<run>/*/raw_daq_data/."""
    idx = {}
    if not os.path.isdir(run_dir):
        return idx
    for sub in os.listdir(run_dir):
        raw = os.path.join(run_dir, sub, RAW_DIR)
        if not os.path.isdir(raw):
            continue
        for root, _, files in os.walk(raw):
            for f in files:
                try:
                    idx.setdefault(f, set()).add(os.path.getsize(os.path.join(root, f)))
                except OSError:
                    pass
    return idx


def has_raw_fdf(subrun_dir):
    raw = os.path.join(subrun_dir, RAW_DIR)
    if not os.path.isdir(raw):
        return False
    for root, _, files in os.walk(raw):
        for f in files:
            if f.endswith('.fdf') and '_pedthr_' not in f:
                try:
                    if os.path.getsize(os.path.join(root, f)) > TRIVIAL_FDF_BYTES:
                        return True
                except OSError:
                    pass
    return False


def plan_scratch(base, runs_dir, skip):
    """Returns (deletable [(path, size)], aux copies [(src, dst)], kept-run report lines)."""
    scratch = os.path.join(base, 'dream_run')
    deletable, copies, kept = [], [], []
    if not os.path.isdir(scratch):
        return deletable, copies, kept
    for run in sorted(os.listdir(scratch)):
        sdir = os.path.join(scratch, run)
        if not os.path.isdir(sdir):
            continue
        if run in skip:
            kept.append(f'  KEEP scratch {run}: {skip[run]}')
            continue
        idx = raw_index(os.path.join(runs_dir, run))
        unmatched_big, run_copies = [], []
        for root, _, files in os.walk(sdir):
            for f in files:
                p = os.path.join(root, f)
                try:
                    size = os.path.getsize(p)
                except OSError:
                    continue
                if size in idx.get(f, ()):
                    continue
                if f.endswith('.fdf'):
                    if size > TRIVIAL_FDF_BYTES:
                        unmatched_big.append((p, size))
                    continue  # 0-byte / header-only hang files: nothing to keep
                if f.endswith(SMALL_AUX_EXT):
                    # dream_run/<run>/<subrun>/file -> Run/<run>/<subrun>/raw_daq_data/file
                    rel = os.path.relpath(root, sdir).split(os.sep)[0]
                    dst_dir = os.path.join(runs_dir, run, rel, RAW_DIR)
                    if rel != '.' and os.path.isdir(dst_dir):
                        run_copies.append((p, os.path.join(dst_dir, f)))
        if unmatched_big:
            kept.append(f'  KEEP scratch {run}: {len(unmatched_big)} FDF(s) with no same-size copy in Run/, '
                        f'e.g. {unmatched_big[0][0]} ({unmatched_big[0][1]} B)')
            continue
        copies.extend(run_copies)
        deletable.append((sdir, tree_size(sdir)))
    return deletable, copies, kept


def plan_derived(runs_dir, skip):
    deletable, skipped = [], []
    if not os.path.isdir(runs_dir):
        return deletable, skipped
    for run in sorted(os.listdir(runs_dir)):
        rdir = os.path.join(runs_dir, run)
        if not os.path.isdir(rdir):
            continue
        if run in skip:
            skipped.append(f'  SKIP {run}: {skip[run]}')
            continue
        for sub in sorted(os.listdir(rdir)):
            sdir = os.path.join(rdir, sub)
            if not os.path.isdir(sdir):
                continue
            present = [d for d in DERIVED_DIRS if os.path.isdir(os.path.join(sdir, d))]
            if not present:
                continue
            if not has_raw_fdf(sdir):
                skipped.append(f'  SKIP {run}/{sub}: no raw data FDFs left -> derived files are the only copy')
                continue
            for d in present:
                p = os.path.join(sdir, d)
                deletable.append((p, tree_size(p)))
    return deletable, skipped


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--base', default='/mnt/cosmic_data/P2', help='project data dir (default /mnt/cosmic_data/P2)')
    ap.add_argument('--delete', action='store_true', help='really delete (default: dry run)')
    ap.add_argument('--exclude', nargs='*', default=[], help='run names to leave untouched')
    ap.add_argument('--active-minutes', type=float, default=60,
                    help='skip runs with any file modified in the last N minutes (default 60)')
    ap.add_argument('--no-scratch', action='store_true', help='leave dream_run/ alone')
    ap.add_argument('--no-derived', action='store_true', help='leave decoded/hits/... alone')
    args = ap.parse_args()

    base = os.path.abspath(args.base)
    runs_dir = os.path.join(base, 'Run')
    if not os.path.isdir(runs_dir):
        sys.exit(f'{runs_dir} not found')

    cutoff = time.time() - 60 * args.active_minutes
    skip = {r: 'excluded on the command line' for r in args.exclude}
    for top in (runs_dir, os.path.join(base, 'dream_run')):
        if not os.path.isdir(top):
            continue
        for run in os.listdir(top):
            p = os.path.join(top, run)
            if run not in skip and os.path.isdir(p) and newest_mtime(p) > cutoff:
                skip[run] = f'modified in the last {args.active_minutes:.0f} min (live run?)'

    print(f'Scanning {base} ...')
    scratch_del, aux_copies, scratch_kept = ([], [], []) if args.no_scratch else plan_scratch(base, runs_dir, skip)
    derived_del, derived_skipped = ([], []) if args.no_derived else plan_derived(runs_dir, skip)

    print('\n=== A) dream_run scratch (duplicate of raw_daq_data) ===')
    for p, s in scratch_del:
        print(f'  {gb(s)}  {p}')
    for line in scratch_kept:
        print(line)
    if aux_copies:
        print(f'  ({len(aux_copies)} small config/log files will first be copied into raw_daq_data)')
    print(f'  -> frees {gb(sum(s for _, s in scratch_del))}')

    print('\n=== B) derived products (decoded/hits/combined/m3_tracking/filtered) ===')
    per_run = {}
    for p, s in derived_del:
        run = os.path.relpath(p, runs_dir).split(os.sep)[0]
        per_run[run] = per_run.get(run, 0) + s
    for run, s in sorted(per_run.items()):
        print(f'  {gb(s)}  {run}')
    for line in derived_skipped:
        print(line)
    print(f'  -> frees {gb(sum(s for _, s in derived_del))}')

    total = sum(s for _, s in scratch_del) + sum(s for _, s in derived_del)
    print(f'\nTOTAL to free: {gb(total)}')
    if not args.delete:
        print('\nDry run only — nothing deleted. Re-run with --delete to free this space.')
        return

    manifest = os.path.join(base, f'DELETED_manifest_keep_raw_{datetime.now():%Y%m%d_%H%M}.txt')
    with open(manifest, 'w') as m:
        m.write(f'# cleanup_keep_raw.py {datetime.now():%Y-%m-%d %H:%M:%S}  base={base}\n')
        for p, s in scratch_del + derived_del:
            m.write(f'{s}\t{p}\n')
    print(f'\nManifest written: {manifest}')

    for src, dst in aux_copies:
        if not os.path.exists(dst):
            shutil.copy2(src, dst)
    for p, s in scratch_del + derived_del:
        shutil.rmtree(p, ignore_errors=True)
        print(f'  deleted {gb(s)}  {p}')
    print(f'\nDone: freed ~{gb(total)}.')


if __name__ == '__main__':
    main()
