#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on April 29 8:39 PM 2024
Created in PyCharm
Created as Cosmic_Bench_DAQ_Control/hv_control.py

@author: Dylan Neff, Dylan
"""

import os
import threading
import time
import csv
import subprocess
from datetime import datetime

from Server import Server
from caen_hv_py.CAENHVController import CAENHVController

# from run_config import Config

# Trip guard (optional, hv_info['trip_guard'] in run_config.py). When a powered
# channel trips, it stops the WHOLE run the same way bash_scripts/stop_run.sh does:
# drop the .stop_run flag and stop RunCtrl. daq_control then leaves the sub-run
# unmarked (resume re-runs it), skips the rest and powers all HV off.
_REPO_DIR = os.path.dirname(os.path.abspath(__file__))
STOP_RUN_FLAG = os.path.join(_REPO_DIR, '.stop_run')  # must match daq_control.py / stop_run.sh
STOP_DREAM_SH = os.path.join(_REPO_DIR, 'bash_scripts', 'stop_dream.sh')

TRIP_GUARD_DEFAULTS = {
    'enabled': False,
    'n_power_off': 2,         # consecutive monitor reads with a channel OFF that should be ON
    'vmon_drop_v': 20.0,      # V below the set value counts as a sag ...
    'n_vmon_low': 10,         # ... for this many consecutive reads (~5 s at 0.5 s/read)
    'imon_max_ua': None,      # optional: sustained current above this (uA) also counts; None = off
    'n_imon_high': 20,        # consecutive reads above imon_max_ua (~10 s)
    'ramp_timeout_min': 20,   # a ramp that has not reached the set values by then = trip
}


def _guard_cfg(hv_info):
    cfg = dict(TRIP_GUARD_DEFAULTS)
    cfg.update(hv_info.get('trip_guard') or {})
    return cfg


def _guarded_channels(hvs):
    """(slot, channel, v0) for every channel that the sub-run powers ON."""
    out = []
    for slot, channel_v0s in hvs.items():
        for channel, v0 in channel_v0s.items():
            if v0 is not None and v0 > 0:
                out.append((int(slot), int(channel), float(v0)))
    return out


def _trip_stop_run(hv_info, sub_run_name, reason, stop_daq=True):
    """Stop the whole run because of an HV trip and leave a record of why."""
    stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    msg = f'{stamp}  sub_run={sub_run_name}  {reason}'
    print('\n' + '!' * 70 + f'\n[TRIP GUARD] {msg}\n[TRIP GUARD] Stopping the run; HV will be powered off.\n' + '!' * 70)
    run_out_dir = hv_info.get('run_out_dir', '')
    for path in (os.path.join(run_out_dir, 'hv_trips.log'),
                 os.path.join(run_out_dir, sub_run_name, 'hv_trip.txt')):
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'a') as f:
                f.write(msg + '\n')
        except OSError as e:
            print(f'[TRIP GUARD] could not write {path}: {e}')
    open(STOP_RUN_FLAG, 'w').close()
    if stop_daq:
        subprocess.call([STOP_DREAM_SH])


def main():
    # config = Config()
    port = 1100
    monitor_stop_event, monitor_print_event, monitor_thread = threading.Event(), threading.Event(), None
    ramped_event = threading.Event()  # set once the current sub-run's HV reached its set values
    while True:
        try:
            with Server(port=port) as server:
                server.receive()
                server.send('HV control connected')
                hv_info = server.receive_json()

                res = server.receive()
                while 'Finished' not in res:
                    if 'Start' in res:
                        monitor_print_event.clear()
                        ramped_event.clear()
                        server.send('HV ready to start')
                        sub_run = server.receive_json()
                        trip = set_hvs(hv_info, sub_run['hvs'])
                        if trip is None:
                            ramped_event.set()
                            server.send(f'HV Set {sub_run["sub_run_name"]}')
                        else:
                            _trip_stop_run(hv_info, sub_run['sub_run_name'], trip, stop_daq=False)
                            server.send(f'HV Trip {sub_run["sub_run_name"]}: {trip}')
                        monitor_print_event.set()
                    elif 'Power Off' in res:
                        server.send('HV ready to power off')
                        power_off_hvs(hv_info)
                        server.send('HV Powered Off')
                    elif 'Begin Monitoring' in res:
                        server.send('Starting HV monitor')
                        sub_run = server.receive_json()
                        monitor_stop_event.clear()
                        monitor_print_event.set()
                        monitor_args = (hv_info, sub_run['hvs'], sub_run['sub_run_name'], monitor_stop_event, monitor_print_event,
                                        ramped_event)
                        monitor_thread = threading.Thread(target=monitor_hvs, args=monitor_args)
                        monitor_thread.start()
                        server.send(f'HV monitoring started for {sub_run["sub_run_name"]}')
                    elif 'End Monitoring' in res:
                        server.send('Stopping HV monitor')
                        if monitor_thread is not None:
                            monitor_stop_event.set()
                            monitor_thread.join()
                            monitor_thread = None
                        server.send('HV Monitor Stopped')
                    else:
                        server.send('Unknown Command')
                    res = server.receive()
            # power_off_hvs(hv_info)
        except Exception as e:
            print(f'Error: {e}\nRestarting hv control server...')
    print('donzo')


def set_hvs(hv_info, hvs):
    """Set and ramp the sub-run HVs. Returns None when ramped, or a trip reason
    (only with the trip guard enabled; without it, waits for the ramp as before)."""
    ip_address, username, password = hv_info['ip'], hv_info['username'], hv_info['password']
    guard = _guard_cfg(hv_info)
    guarded = _guarded_channels(hvs) if guard['enabled'] else []
    off_counts = {}
    ramp_start = time.monotonic()
    with CAENHVController(ip_address, username, password) as caen_hv:
        for slot, channel_v0s in hvs.items():
            for channel, v0 in channel_v0s.items():
                if v0 is None:  # Monitor only, skip setting
                    continue
                power = caen_hv.get_ch_power(int(slot), int(channel))
                if v0 == 0:  # If 0 V, turn off channel without setting voltage
                    if power:
                        caen_hv.set_ch_pw(int(slot), int(channel), 0)
                else:
                    caen_hv.set_ch_v0(int(slot), int(channel), v0)
                    if not power:
                        caen_hv.set_ch_pw(int(slot), int(channel), 1)

        all_ramped = False
        while not all_ramped:
            all_ramped = True
            print('\nChecking HV ramp...')
            for slot, channel_v0s in hvs.items():
                for channel, v0 in channel_v0s.items():
                    if v0 is None:  # Monitor only, nothing to ramp to
                        continue
                    vmon = caen_hv.get_ch_vmon(int(slot), int(channel))
                    if abs(vmon - v0) > 1.5:  # Make sure within 1.5 V of set value
                        all_ramped = False
                        print(f' Slot {slot}, Channel {channel} not ramped: {vmon:.2f} V --> {v0} V')
            if not all_ramped and guard['enabled']:
                for slot, channel, v0 in guarded:
                    if caen_hv.get_ch_power(slot, channel):
                        off_counts[(slot, channel)] = 0
                        continue
                    off_counts[(slot, channel)] = off_counts.get((slot, channel), 0) + 1
                    if off_counts[(slot, channel)] >= 2:  # two ramp checks ~10 s apart
                        return f'channel {slot}:{channel} switched OFF (tripped) while ramping to {v0:.0f} V'
                if time.monotonic() - ramp_start > 60 * guard['ramp_timeout_min']:
                    return f'HV not ramped after {guard["ramp_timeout_min"]} min (sag/over-current?)'
            if not all_ramped:
                print('Waiting for HV to ramp...')
                time.sleep(10)  # Make sure not to wait too long, after 15s crate times out
        print('HV Ramped')
        return None


def power_off_hvs(hv_info):
    ip_address, username, password = hv_info['ip'], hv_info['username'], hv_info['password']
    print('Powering off HV...')
    with CAENHVController(ip_address, username, password) as caen_hv:
        for slot in range(hv_info['n_cards']):
            for channel in range(hv_info['n_channels_per_card']):
                power = caen_hv.get_ch_power(int(slot), int(channel))
                if power:
                    caen_hv.set_ch_pw(int(slot), int(channel), 0)
    print('HV Powered Off')


# def monitor_hvs(hv_info, hvs, sub_run_name, stop_event):
#     """
#     Monitor the voltage and current of each HV channel and log the readings.
#     :param hv_info:
#     :param hvs:
#     :return:
#     """
#     ip_address, username, password = hv_info['ip'], hv_info['username'], hv_info['password']
#     run_out_dir = hv_info['run_out_dir']
#     sub_run_out_dir = f'{run_out_dir}/{sub_run_name}'
#     os.makedirs(sub_run_out_dir, exist_ok=True)
#     log_file_path = f'{sub_run_out_dir}/hv_monitor.csv'
#
#     with open(log_file_path, 'w') as log_file:
#         with CAENHVController(ip_address, username, password) as caen_hv:
#             while not stop_event.is_set():
#                 for slot, channel_v0s in hvs.items():
#                     for channel, v0 in channel_v0s.items():
#                         power = caen_hv.get_ch_power(int(slot), int(channel))
#                         vmon = caen_hv.get_ch_vmon(int(slot), int(channel))
#                         imon = caen_hv.get_ch_imon(int(slot), int(channel))


def monitor_hvs(hv_info, hvs, sub_run_name, stop_event, print_event, ramped_event=None):
    """
    Monitor the voltage and current of each HV channel and log the readings.
    Logs to CSV and prints human-readable output to the screen.
    With the trip guard enabled, also stops the run when a powered channel trips
    (checked only after the ramp has finished, i.e. ramped_event is set).
    """
    guard = _guard_cfg(hv_info)
    guarded = {(s, c): v0 for s, c, v0 in _guarded_channels(hvs)} if guard['enabled'] else {}
    counts = {}  # (slot, channel, kind) -> consecutive reads
    tripped = False
    if guarded:
        print(f'[TRIP GUARD] armed for {sub_run_name}: channels {sorted(guarded)}')
    ip_address, username, password = hv_info['ip'], hv_info['username'], hv_info['password']
    run_out_dir = hv_info['run_out_dir']
    monitor_interval = hv_info.get('monitor_interval', 10)  # seconds
    sub_run_out_dir = f'{run_out_dir}/{sub_run_name}'
    os.makedirs(sub_run_out_dir, exist_ok=True)
    log_file_path = f'{sub_run_out_dir}/hv_monitor.csv'

    # Build headers dynamically based on hvs dict
    headers = ["timestamp"]
    for slot, channel_v0s in hvs.items():
        for channel in channel_v0s.keys():
            prefix = f"{slot}:{channel}"
            headers.extend([f"{prefix} power", f"{prefix} v0", f"{prefix} vmon", f"{prefix} imon"])

    with open(log_file_path, 'w', newline='') as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(headers)  # write headers once

        with CAENHVController(ip_address, username, password) as caen_hv:
            next_time = time.monotonic()  # drift-corrected scheduler
            while not stop_event.is_set():
                next_time += monitor_interval
                now = datetime.now()
                # Millisecond-resolution timestamp so sub-second monitor_interval
                # values produce distinct, sortable timestamps.
                row = [now.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]]

                if print_event.is_set():
                    print(f"Monitoring HV \n{now.strftime('%H:%M:%S.%f')[:-3]}")
                for slot, channel_v0s in hvs.items():
                    for channel, v0 in channel_v0s.items():
                        power = caen_hv.get_ch_power(int(slot), int(channel))
                        vmon = caen_hv.get_ch_vmon(int(slot), int(channel))
                        imon = caen_hv.get_ch_imon(int(slot), int(channel))

                        row.extend([power, v0, vmon, imon])  # Append to row

                        key = (int(slot), int(channel))
                        if (key in guarded and not tripped and ramped_event is not None
                                and ramped_event.is_set()):
                            v_set = guarded[key]
                            checks = (
                                ('off', not power, guard['n_power_off'],
                                 f'channel {slot}:{channel} switched OFF (tripped); set {v_set:.0f} V'),
                                ('low', bool(power) and vmon < v_set - guard['vmon_drop_v'], guard['n_vmon_low'],
                                 f'channel {slot}:{channel} sagged to {vmon:.1f} V (set {v_set:.0f} V), I={imon:.3f} uA'),
                                ('high', guard['imon_max_ua'] is not None and imon > guard['imon_max_ua'],
                                 guard['n_imon_high'],
                                 f'channel {slot}:{channel} current {imon:.3f} uA > {guard["imon_max_ua"]} uA'),
                            )
                            for kind, bad, n_needed, reason in checks:
                                n = counts.get((slot, channel, kind), 0) + 1 if bad else 0
                                counts[(slot, channel, kind)] = n
                                if n >= n_needed and not tripped:
                                    tripped = True
                                    _trip_stop_run(hv_info, sub_run_name, reason)

                        if print_event.is_set():
                            v0_str = 'manual' if v0 is None else f'{v0:.2f}'
                            print(  # Human-readable output
                                f"Slot {slot} Channel {channel}: "
                                f"power={'on' if power else 'off'}, "
                                f"v set={v0_str}, v mon={vmon:.2f}, i mon={imon:.3f}"
                            )

                writer.writerow(row)
                csvfile.flush()  # ensure data is written to disk

                # Sleep until the next scheduled tick so the true cadence stays
                # close to monitor_interval regardless of how long the crate
                # queries took. If we have fallen behind, reset rather than
                # bursting a backlog of reads.
                sleep_s = next_time - time.monotonic()
                if sleep_s > 0:
                    time.sleep(sleep_s)
                else:
                    next_time = time.monotonic()


if __name__ == '__main__':
    main()
