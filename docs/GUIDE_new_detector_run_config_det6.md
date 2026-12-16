# Setting up a bench run for a new detector with `run_config.py` (example: det6)

Cosmic bench, DREAM read-out, rays machine (`ssh rays_daplxa`, user `usernsw`), repo `~/Cosmic_Bench_DAQ_Control`.
Written 16 Dec 2026 for det6 (P2_6).

## The chamber: det6 = P2_6

| | |
|---|---|
| Bulked | 19 Nov 2026 at Saclay (Alex, Enzo, Eliot), mesh tension 12 N/cm |
| Pillar mask | `V3B_final`: 0.50 mm pillars in 5 zones, one per connector pair (zone 1 c1-2 square 2.00 mm; zone 2 c3-4 hex 3.47 mm; zone 3 c5-6 hex 5.93 mm; zone 4 c7-8 hex 4.91 mm; zone 5 c9-10 hex 4.11 mm) |
| Known issue | mesh detached in the two central zones, 3 and 4 (connectors 5-8); the rest looks good |
| Bench position | upper shelf |
| HV | mesh CAEN 1.000 = (1, 0), drift 1.001 = (1, 1) (the channels det4 used) |
| Read-out | FEU 6 and FEU 7; which detector connectors go to which FEU input is not known yet |

## Watch out: the shelf names in the code

In `run_config.py`, **P1 is the LOWER shelf** (`p1_z = 227` mm, where det4 and det5 sat) and **P2 is the UPPER
shelf** (`p2_z = 697` mm). det6 is on the upper shelf, so its z is `p2_z`. A wrong z puts the M3 tracks ~470 mm off
the chamber and the alignment fails.

The HV channels follow the cable, not the shelf: the upper-shelf chambers so far (P2_1, P2_3) were on (1, 2)/(1, 3).
If the det6 HV cable is the one det4 used, it is (1, 0)/(1, 1). Check the cable before the first ramp.

## How the file works

- `run_config.py` holds one Python class, `Config`. Running `python run_config.py` writes
  `config/json_run_configs/run_config.json`; `daq_control.py` only ever reads that JSON.
- `run_config_pedestals.py` imports the same `Config`, so the pedestal run uses the detector list and HV channels set
  here. **Always edit `run_config.py` first, then take pedestals, then start the run.**
- `self.detectors` is a library of every chamber ever installed. Only the names in `self.included_detectors` go into
  the JSON.
- Each chamber's `dream_feus` map decides which FEU inputs are read out (`set_feus_from_detectors: True`): FEUs 6 and 7
  are switched on automatically once `P2_6` is in the list.

## The servers and the tmux sessions

The bench runs as a client-server system: long-lived **servers** each own one piece of hardware, and a **client**
(`daq_control.py`) tells them what to do for every sub-run. Everything lives in **tmux** sessions on rays, so it keeps
running when you log out.

| tmux session | what runs in it | role |
|---|---|---|
| `hv_control` | `python hv_control.py` (server, port 1100) | talks to the CAEN HV crate (192.168.10.81): ramps channels, writes `hv_monitor.csv` every 0.5 s, trip guard |
| `dream_daq` | `python dream_daq_control.py` (server, port 1101) | writes the DREAM `.cfg` for each sub-run, runs `RunCtrl` (the FEU DAQ), copies the FDF files on the fly into `Run/` |
| `daq_control` | an empty shell; you type `daq_control.py` here (via `start_run.sh`) | the **client**: reads `run_config.json`, and for each sub-run asks `hv_control` to ramp, then `dream_daq` to take data for `run_time`, then moves on; prints `donzo` at the end |
| `processor` | `python processor_watcher.py config/processor_config.json` | independent of the run: watches `Run/` and decodes new FDF files (see "Where the data go") |
| `flask_server` | `flask_app/start_flask.sh` | web dashboard for monitoring and run control |
| `run_watch` | `bash_scripts/watch_run.sh` (optional) | read-only watchdog: writes OK/ALERT lines to `logs/run_watch_<run>.log` |

Useful tmux commands:

```bash
tmux ls                          # list the sessions
tmux attach -t daq_control       # look at one (detach again with Ctrl-b then d; never Ctrl-c unless you mean it)
tmux capture-pane -t hv_control -p | tail -20   # read the last lines without attaching
```

Starting and restarting:

- **Normally the servers are already up** (`tmux ls` shows `hv_control`, `dream_daq`, `daq_control`, `flask_server`).
  An idle `hv_control` pane ends with `Listening on 0.0.0.0:1100`, an idle `dream_daq` pane with
  `Listening on 0.0.0.0:1101`, and an idle `daq_control` pane with `donzo` from the last run.
- **If they are not up** (after a reboot): `bash start_servers.sh` from the repo. It activates `.venv` and starts the
  four sessions with `bash_scripts/start_tmux.sh` (which skips a session that already exists).
- **If a server is stuck** (no answer, error loop): `bash bash_scripts/restart_daq_tmux_processes.sh` kills the four
  sessions and starts them again. Do it only when no run is going; the HV is not powered off by this.
- The `processor` session is started by hand (step 8 below); stop it with Ctrl-c in its pane.

Stopping:

| script | what it does |
|---|---|
| `bash_scripts/stop_run.sh` | stops the WHOLE run: drops a `.stop_run` flag, stops `RunCtrl`; `daq_control` skips the remaining sub-runs and powers all HV off |
| `bash_scripts/stop_sub_run.sh` | stops only the CURRENT sub-run; the run continues with the next one (the cut sub-run is not marked complete, so a resume re-runs it) |
| `bash_scripts/stop_dream.sh` | stops `RunCtrl` in the `dream_daq` session only (sends `g`, then SIGINT/SIGTERM if needed); used by the two above |

## The web GUI (start and stop runs from another machine)

The `flask_server` tmux session serves a web page on rays, port **5001**. Everything the buttons do is one of the
scripts above, so the GUI and the command line can be mixed.

### Opening it

- **From a machine on the CEA network** (lab PC, laptop on the CEA network or VPN): open
  **http://sedipcaa28.extra.cea.fr:5001** in a browser. Nothing has to be installed or enabled on your machine.
- **From outside**, or if that address does not answer: open an SSH tunnel through the gateway `daplxa` and use your
  local port. This needs an account on `daplxa.extra.cea.fr` and the ssh key for `usernsw@sedipcaa28`:

  ```bash
  ssh -N -L 5001:localhost:5001 -J <your_user>@daplxa.extra.cea.fr usernsw@sedipcaa28.extra.cea.fr
  # leave it running, then open http://localhost:5001
  ```
- **If the page does not load at all**, the Flask server itself is down: on rays, `tmux ls` should show
  `flask_server`; if not, `bash start_servers.sh` (it only starts the sessions that are missing).

Anyone who can open the page can start and stop runs and ramp the HV: do not share the address outside the team.

### What is on the page

- **DAQ Overview:** state of the servers and of `RunCtrl`, disk space, and the **Project** (must be **P2**; the
  `Switch` button changes `PROJECT` in `run_config.py`, i.e. which data folder is used).
- **HV Monitor:** plots of the voltages and currents from `hv_monitor.csv`, per run and sub-run.
- **Online QA** and **Analysis:** the QA plots of `qa_watcher.py`, per run, sub-run and detector.

### The buttons

| button | what it runs | notes |
|---|---|---|
| **Start Run** | `python run_config.py`, then `start_run.sh run_config.json` | asks for confirmation and shows the run name. It **always regenerates the JSON from `run_config.py`**: edit `run_config.py` first (steps 1-5 below); a hand-made JSON is ignored |
| **Take Pedestals** | `run_pedestals.sh` | the 200 V pedestal run of step 7; uses the detectors and HV channels of `run_config.py` |
| **Stop Sub-Run** | `stop_sub_run.sh` | ends the current sub-run, the run continues |
| **Stop Run** | `stop_run.sh` | ends the whole run, all HV off |
| **Start Processor** | `python processor_config.py`, then `processor_watcher.py` in the `processor` session | **regenerates `processor_config.json` from `processor_config.py`**: set `'include_runs': ['<run_name>']` in `processor_config.py` (not in the JSON) before clicking |
| **Stop Processor** | kills the `processor` session | |
| **Start QA / Stop QA / Rerun QA** | `qa_watcher.py` | optional quick plots |
| **Restart All** | `restart_daq_tmux_processes.sh` | restarts the four server sessions; only when no run is going |
| **Git Reset** | `git reset --hard origin` then `git pull` | **do not press it.** On rays the code is 14 commits ahead of what rays knows as `origin`, and rays may not reach GitHub: it would put the bench back on an old version and throw away any un-committed edit of `run_config.py` |

### A run from the GUI, in order

1. Edit `run_config.py` on rays (steps 1-5 below; this part needs a terminal: `ssh` to rays, or a terminal on the
   bench PC). Run `python run_config.py` once and check the JSON (step 6).
2. **Take Pedestals**; wait until the DAQ Overview shows the DAQ idle again (or `donzo` in the `daq_control` pane).
3. Set `include_runs` in `processor_config.py`, then **Start Processor**.
4. **Start Run**, check the run name in the confirmation box, OK.
5. Watch the **HV Monitor** (ramp to the set values, currents) and, after ~10 minutes, the data files (step 9).
6. To stop early: **Stop Run** (or **Stop Sub-Run** to skip to the next point).

## Step by step

### 0. Back up the current file

```bash
ssh rays_daplxa
cd ~/Cosmic_Bench_DAQ_Control
cp run_config.py run_config.py.bak_det4_12-8-26
```

### 1. Run name (around line 58)

Comment out the det4 line and add:

```python
self.run_name = 'p2_det6_<what>_<M-D-YY>'   # e.g. p2_det6_alignment_mesh_scan_12-17-26
```

It becomes the data folder `/mnt/cosmic_data/P2/Run/<run_name>/`. Never reuse an existing name: with `resume=True`
the sub-runs already marked complete there are skipped.

### 2. Start time (around line 79)

`START_AT = None` starts immediately; a `'YYYY-MM-DD HH:MM:SS'` string makes `daq_control` wait until then.

### 3. Add the det6 entry to `self.detectors`

Copy the `P2_4` block (around lines 730-795) and change it:

```python
{
    'name': 'P2_6',
    'description': 'Bulked 19-11-26 by Alex+Enzo+Eliot, mesh 12 N/cm, mask V3B_final '
                   '(5 pillar zones by connector pair). Mesh detached in zones 3-4 '
                   '(connectors 5-8). Upper shelf (p2_z), FEUs 6/7.',
    'det_type': 'P2',
    'resist_type': 'none',
    'bulked_from': 'Alex+Enzo+Eliot',
    'det_center_coords': {
        'x': 0, 'y': 0,
        'z': self.bench_geometry['p2_z'] + self.bench_geometry['board_thickness'],  # UPPER shelf
    },
    'det_orientation': {'x': 0, 'y': 0, 'z': 0},
    'hv_channels': {
        'drift': (1, 1),   # check the cable: (1, 3) if it is on the upper-shelf HV cable
        'mesh': (1, 0),    # (1, 2) in that case
    },
    # Connectors on the detector: NOT KNOWN YET. Placeholder = the standard P2 cabling
    # (connectors 2-9 -> FEU 6 inputs 1-8, then FEU 7 inputs 1-8). Fix when the cables are on.
    'dream_feus': {
        'c_2_bot': (6, 1), 'c_2_top': (6, 2),
        'c_3_bot': (6, 3), 'c_3_top': (6, 4),
        'c_4_bot': (6, 5), 'c_4_top': (6, 6),
        'c_5_bot': (6, 7), 'c_5_top': (6, 8),
        'c_6_bot': (7, 1), 'c_6_top': (7, 2),
        'c_7_bot': (7, 3), 'c_7_top': (7, 4),
        'c_8_bot': (7, 5), 'c_8_top': (7, 6),
        'c_9_bot': (7, 7), 'c_9_top': (7, 8),
    },
    'dream_feu_orientation': {k: 'rotated_inverted' for k in [
        f'c_{c}_{h}' for c in range(2, 10) for h in ('bot', 'top')]},
},
```

How to read `dream_feus`:

- Each detector connector has two halves, `bot` and `top`; each half goes to one FEU input, `(FEU number, input 1-8)`.
- An entry tells the DAQ to read that input and tells the analysis which pads it carries.
- When the cabling is known, edit the `c_N` keys to match (detector connector N -> FEU input).
- To leave a half out (not plugged, or drawing current), comment its line out in **both** dicts, as was done for det4's
  connectors 2 and 7.
- The raw data do not depend on this map, so a mapping mistake can be corrected afterwards; the analysis
  (`std_census.py`) finds moved or flipped connector halves from the data.

### 4. Included detectors (around line 529)

```python
self.included_detectors = ['P2_6',
                           'm3_bot_bot', 'm3_bot_top', 'm3_top_bot', 'm3_top_top']
```

Keep the four M3 planes: FEU 1 is the trigger, and they give the reference tracks.

### 5. Sub-runs and HV (around lines 223-266)

Each sub-run is a dict: `sub_run_name`, `run_time` in minutes, and `hvs` as `{card: {channel: volts}}`. They run in
the order they are appended. Replace the det4 block with a det6 one, for example:

```python
det6_mesh_max = 430                     # never above 430 V on the mesh

def p2_hvs(mesh, drift):
    assert mesh <= det6_mesh_max
    return {
        0: {8: 500, 9: 500, 10: 500, 11: 500},   # M3 drift (keep)
        1: {0: mesh, 1: drift, 2: 0, 3: 0},       # P2_6 mesh 1.000 / drift 1.001; 1.002/1.003 held at 0
        3: {8: 455, 9: 455, 10: 455, 11: 455},   # M3 mesh (keep)
    }

# first look: mesh going UP in 10 V steps (detached zones 3-4), drift gap 300 V
for mesh in range(340, det6_mesh_max + 1, 10):
    self.sub_runs.append({'sub_run_name': f'mesh_scan_det6_{mesh}_{mesh + 300}',
                          'run_time': 30, 'hvs': p2_hvs(mesh, mesh + 300)})
```

- A drift scan or a long run is added the same way: copy the det4 loops and rename them.
- The HV range is to be agreed with Alexandra before the first ramp (detached zones, whether to HV-train first).
- `trip_guard` in `self.hv_info` (around line 156) stops the whole run and powers all HV off on a trip or a sag. Keep
  it on; `imon_max_ua` (e.g. 8) also stops on a sustained current.

### 6. Generate the JSON and check it

```bash
python run_config.py                     # prints the run name and "donzo"
python -c "import json;c=json.load(open('config/json_run_configs/run_config.json'));print(c['run_name'],c['included_detectors'],c['dream_daq_info']['included_feus'],c['dream_daq_info']['feu_connectors']);[print(s['sub_run_name'],s['run_time'],s['hvs']['1']) for s in c['sub_runs']]"
```

Check: included FEUs `[1, 6, 7]`, the FEU 6/7 inputs are the cabled ones, the HV list is the intended one.

### 7. Pedestals

With LV on, as usual. It sets 200 V on the same channels for 10 s:

```bash
bash bash_scripts/run_pedestals.sh       # wait for "donzo" in the daq_control tmux
```

### 8. Processor (online decoding)

Set `'include_runs': ['<run_name>']` in `processor_config.py` and regenerate the JSON, then start the watcher in the
`processor` tmux session (or click **Start Processor** in the GUI, which does both):

```bash
python processor_config.py               # writes config/processor_config.json
python processor_watcher.py config/processor_config.json
```

Edit the `.py`, not only the JSON: the GUI button regenerates the JSON from the `.py` and would undo a JSON-only edit.

### 9. Start, watch, stop

```bash
bash bash_scripts/start_run.sh run_config.json      # sends it to the daq_control tmux
bash bash_scripts/watch_run.sh start                # watchdog, log in logs/run_watch_<run>.log
bash bash_scripts/stop_run.sh                       # clean stop of the whole run, all HV off
```

After ~10 minutes of the first sub-run, check that FDF files for FEU 01, 06 and 07 grow in
`/mnt/cosmic_data/P2/Run/<run_name>/<sub_run>/raw_daq_data/`.

### 10. Afterwards

Commit `run_config.py` with a message naming the run: the repo history is how old series are traced (e.g. the det2
series is in commit `9c633c8`). Tell Alexandra the run name, so it can be registered for the analysis
(`p2db register-run ... --det det6 --det-name P2_6 --mask v3b_final`).

## Where the data go, and which code writes what

### On rays, during the run

```
/mnt/cosmic_data/P2/
├── dream_run/<run_name>/<sub_run>/        scratch: RunCtrl writes the FDFs here first
├── Run/<run_name>/                         the run tree everything else works on
│   ├── run_config.json                     copy of the config used (detectors, HV, sub-runs)
│   ├── dream_daq.log
│   ├── hv_trips.log                        only if the trip guard fired
│   └── <sub_run>/
│       ├── hv_monitor.csv                  every HV channel: set, vmon, imon, every 0.5 s   (hv_control.py)
│       ├── .subrun_complete                marker written when the sub-run finished cleanly (daq_control.py)
│       ├── raw_daq_data/                   FDFs + .cfg + pedestal files                     (dream_daq_control.py)
│       ├── decoded_root/                   one ROOT file per FEU and file number             (decode)
│       ├── hits_root/                      hits per FEU (*_06_hits.root, *_07_hits.root)    (analyze_waveforms)
│       ├── combined_hits_root/             all FEUs merged per event (*_feu-combined_hits.root)  (combine_feus_hits)
│       └── m3_tracking_root/               M3 reference tracks (*_rays.root)                 (M3 tracking)
├── pedestals/pedestals_<date>/             dedicated 200 V pedestal runs (run_pedestals.sh)
└── dream_config/CosmicTb_P2.cfg            the DREAM config template
```

File names: `CosTb_<sub_run>_datrun_<YYMMDD>_<HHhMM>_<file number>_<FEU>.fdf`, e.g.
`CosTb_alignment_det4_430_730_datrun_261208_10H22_000_06.fdf`. A new file number starts every 1000 MB.

### The chain, step by step

1. **`RunCtrl`** (started by `dream_daq_control.py`) writes the raw FDF files of FEU 1 (M3 + trigger), 6 and 7 into
   `dream_run/<run>/<sub_run>/`.
2. **`dream_daq_control.py`** copies each closed FDF into `Run/<run>/<sub_run>/raw_daq_data/` while the run goes on
   (`copy_on_fly`) and deletes the scratch copy once the sizes match (`remove_scratch_after_copy`). It also copies
   the sub-run's `.cfg` and the `latest` pedestal files there.
3. **`processor_watcher.py`** (the `processor` session) polls `Run/` every 30 s and, for every new FDF group:
   - **P2 FEUs (6, 7):** `decode` -> `decoded_root/`, then `analyze_waveforms` (pedestal and common-noise subtraction,
     hit finding on the waveforms) -> `hits_root/`, then `combine_feus_hits` merges the FEUs event by event ->
     `combined_hits_root/`. The three binaries come from `~/mm_dream_reconstruction/build/`.
   - **M3 FEU (1):** `~/cosmic_bench_m3_tracking/run_tracking_single.sh` reconstructs the reference tracks ->
     `m3_tracking_root/`.
   - Which runs it processes is set by `include_runs` in `config/processor_config.json`.
4. **`qa_watcher.py`** (optional, from the flask UI) makes quick QA plots from `combined_hits_root/`.

### After the run

- **The analysis** uses `combined_hits_root/`, `hits_root/` (pedestals), `m3_tracking_root/`, `hv_monitor.csv` and
  `run_config.json`. Alexandra copies these with `rsync` from rays to the analysis disk and runs the P2 analysis
  pipeline (`P2_basket_analysis/cosmic_bench_analysis`, `run_p2_pipeline.sh`) on them.
- **Backup:** `scripts/relay_backup_to_eos.py` copies `Run/` and `pedestals/` to CERN EOS (never the `dream_run/`
  scratch).
- **Disk space:** a run costs ~5 GB/h. `scripts/cleanup_keep_raw.py` (dry run by default, `--delete` to act) removes
  the derived ROOT files and the scratch copies but keeps the raw FDFs, configs, HV logs and pedestals, so
  everything can be reprocessed. Check `df -h /mnt/cosmic_data` before a long run.

## Manual DREAM test without `daq_control`

From a folder holding a `.cfg` and the `Grace_*.par` files, e.g. `/mnt/cosmic_data/P2/Run/test1`:

```bash
cd /mnt/cosmic_data/P2/Run/test1
RunCtrl -c CosmicTb_P2.cfg -f test1 -b
```

`-c` config, `-f` tag in the file names, `-b` batch mode (what `dream_daq_control.py` uses). Stop it by typing `g`
in that terminal (ends the current phase) or Ctrl-c. (`stop_dream.sh` sends `g` to the `dream_daq` tmux session, so
for a RunCtrl started by hand elsewhere it only reaches it through its SIGINT fallback.) In this mode the HV is not
touched, the files stay in the folder you started from, and nothing is copied or processed automatically.
