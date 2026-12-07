#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Backup watcher configuration for the cosmic bench (rays machine).
Edit the constants below, then run this script to regenerate config/backup_config.json;
bash_scripts/start_backup.sh does both and starts backup_watcher.py in the
`backup_watcher` tmux session.

Destination: next to the VMM lab bench backup on EOS
(/eos/experiment/ntof/data/x17/p2_sps_july/vmm_cosmic_run_oct26/), in its own
directory Cosmic_TB_data/<PROJECT>/ — e.g. Cosmic_TB_data/P2/Run/<run>/<subrun>/.

Runtime requirements on rays:
  * xrdcp/xrdfs in PATH  (e.g. `conda install -c conda-forge xrootd`, or ~/bin symlinks;
    backup_watcher prepends ~/bin to PATH so tmux sessions find them)
  * a CERN Kerberos ticket: start_backup.sh runs `kinit -r 5d akallits@CERN.CH` (asks the
    CERN password) when there is none; the watcher renews it every hour (kinit -R) for 5 days.
  * optional, for unattended re-kinit after those 5 days: ~/.cern_pass.gpg
    (GPG-encrypted CERN password).
"""

import json
import os

from run_config import BASE_DATA_DIR, PROJECT

SOURCE_DIR     = BASE_DATA_DIR  # /mnt/cosmic_data/P2/
EOS_DIR        = f'/eos/experiment/ntof/data/x17/p2_sps_july/Cosmic_TB_data/{PROJECT}/'
XROOTD_URL     = 'root://eospublic.cern.ch'  # serves /eos/experiment (same as the VMM bench)
CERN_PRINCIPAL = 'akallits@CERN.CH'
GPG_PASS_FILE  = os.path.expanduser('~/.cern_pass.gpg')

CONFIG = {
    # Local top-level data directory
    'source_dir': SOURCE_DIR,

    # EOS destination path (mirrored structure). Transfers use the native xrootd
    # protocol (xrdcp/xrdfs), NOT a FUSE mount.
    'eos_dir': EOS_DIR,

    # Native xrootd endpoint for the EOS instance holding eos_dir. Full URLs are
    # built as f"{xrootd_url}//{absolute_eos_path}" (note the double slash).
    'xrootd_url': XROOTD_URL,

    # Subdir of source_dir that gets smart per-subrun sync (daq_control writes Run/<run>/<subrun>/)
    'runs_subdir': 'Run',

    # Subdirs of source_dir to never sync. dream_run/ is the copy_on_fly scratch
    # (a byte-identical duplicate of Run/<run>/<subrun>/raw_daq_data/).
    'exclude_dirs': ['dream_run'],

    # GPG-encrypted CERN password file (only needed once the 5-day renewable ticket runs out)
    'gpg_pass_file': GPG_PASS_FILE,

    # Kerberos principal for kinit
    'cern_principal': CERN_PRINCIPAL,

    # Seconds between kinit renewal attempts (ticket lasts ~25h, renew well before expiry)
    'kinit_interval': 3600,

    # Run filtering for Run/ (same semantics as processor_config.py). None = every run,
    # newest first — the first start uploads the whole P2 history, which was never
    # backed up off rays.
    'include_runs': None,   # e.g. ['p2_det4_alignment_mesh_drift_scan_long_run_430_12-7-26']
    'exclude_runs': None,

    # Watcher behavior
    'poll_interval':       30,     # seconds between runs-dir scans
    'stale_run_days':      10,     # runs with no new data for this many days are synced once, then skipped
    'extra_sync_interval': 300,    # seconds between full syncs of the other subdirs (pedestals/, ...)
    'reconcile_interval':  86400,  # once a day, while idle: verify every run vs EOS, re-copy gaps

    # Extra arguments passed verbatim to xrdcp (e.g. ['--retry', '3']). '-f' and '-p' always applied.
    'xrdcp_extra_args': [],
}

if __name__ == '__main__':
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config', 'backup_config.json')
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, 'w') as f:
        json.dump(CONFIG, f, indent=4)
    print(f'Written: {out_path}')
