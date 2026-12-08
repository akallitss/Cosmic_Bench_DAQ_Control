#!/bin/bash
# Run watchdog for the cosmic bench (runs ON rays, read-only: it never stops or changes anything).
#
#   bash bash_scripts/watch_run.sh start [RUN_NAME]   # starts it in tmux session 'run_watch'
#   bash bash_scripts/watch_run.sh stop
#   tail -f logs/run_watch_<RUN_NAME>.log             # read it
#
# RUN_NAME defaults to the run in config/json_run_configs/run_config.json.
# Every INTERVAL s it writes one "OK ..." line, plus "ALERT ..." lines for:
#   - a required tmux session gone            - the HV trip guard fired (hv_trips.log)
#   - no FDF data written for STALL_MIN min   - a FEU's newest datrun FDF stuck at 0 B (DAQ hang)
#   - disk below DISK_MIN_GB                  - hv_monitor.csv not updated for HV_STALE_MIN min
#   - new error/traceback text in the daq_control / dream_daq panes
# and "RUN COMPLETE" (then exits) when daq_control prints donzo.
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR" || exit 1

if [ "$1" = "start" ]; then
    RUN_NAME="${2:-$(python -c 'import json;print(json.load(open("config/json_run_configs/run_config.json"))["run_name"])')}"
    tmux has-session -t run_watch 2>/dev/null && tmux kill-session -t run_watch
    tmux new-session -d -s run_watch "bash $REPO_DIR/bash_scripts/watch_run.sh run $RUN_NAME"
    echo "run_watch started for $RUN_NAME -> $REPO_DIR/logs/run_watch_$RUN_NAME.log"
    exit 0
elif [ "$1" = "stop" ]; then
    tmux kill-session -t run_watch 2>/dev/null && echo "run_watch stopped"
    exit 0
elif [ "$1" != "run" ] || [ -z "$2" ]; then
    echo "Usage: $0 start [RUN_NAME] | stop"; exit 1
fi

RUN_NAME="$2"
P2_DIR="/mnt/cosmic_data/P2"
RUN_DIR="$P2_DIR/Run/$RUN_NAME"
DREAM_DIR="$P2_DIR/dream_run/$RUN_NAME"
LOG="$REPO_DIR/logs/run_watch_$RUN_NAME.log"
INTERVAL=120      # s between checks
STALL_MIN=20      # min without any FDF growth -> alert (HV ramps between subruns take a few min)
ZERO_MIN=10       # min a datrun FDF may sit at 0 B before it counts as a hang
DISK_MIN_GB=20
HV_STALE_MIN=15

mkdir -p "$(dirname "$LOG")"
log(){ echo "$(date '+%F %T') $*" >> "$LOG"; }
log "=== watch_run started (pid $$) for $RUN_NAME ==="
prev_err=""; trips_seen=0; start_ts=$(date +%s); last_subrun=""

while true; do
    now=$(date +%s)

    for s in hv_control dream_daq daq_control processor; do
        tmux has-session -t "$s" 2>/dev/null || log "ALERT tmux session '$s' is gone"
    done

    pane=$(tmux capture-pane -J -t daq_control -p 2>/dev/null | grep -v '^$' | tail -40)
    dpane=$(tmux capture-pane -J -t dream_daq -p 2>/dev/null | grep -v '^$' | tail -40)

    err=$(printf '%s\n%s\n' "$pane" "$dpane" | grep -iE 'traceback|exception|refused|error|failed|missmatch' | tail -3)
    if [ -n "$err" ] && [ "$err" != "$prev_err" ]; then
        log "ALERT error text in daq panes: $(echo "$err" | tr '\n' '|')"
        prev_err="$err"
    fi

    if [ -f "$RUN_DIR/hv_trips.log" ]; then
        n=$(wc -l < "$RUN_DIR/hv_trips.log")
        if [ "$n" -gt "$trips_seen" ]; then
            log "ALERT HV TRIP GUARD fired: $(tail -1 "$RUN_DIR/hv_trips.log")"
            trips_seen=$n
        fi
    fi

    if echo "$pane" | tail -4 | grep -q '^donzo'; then
        log "RUN COMPLETE — daq_control printed donzo. watch_run exiting."
        exit 0
    fi

    # Data flow: newest FDF mtime in scratch (live file) and Run/ (copies)
    newest=$(find "$RUN_DIR" "$DREAM_DIR" -name '*datrun*.fdf' -printf '%T@\n' 2>/dev/null | sort -n | tail -1)
    nfdf=$(find "$RUN_DIR" -name '*datrun*.fdf' 2>/dev/null | wc -l)
    if [ -n "$newest" ]; then
        age_min=$(( (now - ${newest%.*}) / 60 ))
        [ "$age_min" -ge "$STALL_MIN" ] && log "ALERT no FDF data written for ${age_min} min (DAQ hang or long HV ramp?)"
    else
        age_min=-1
        [ $(( (now - start_ts) / 60 )) -ge "$STALL_MIN" ] && log "ALERT no datrun FDF files at all yet"
    fi

    # Hang signature: a datrun file that stays at 0 bytes
    zero=$(find "$DREAM_DIR" "$RUN_DIR" -name '*datrun*.fdf' -size 0 -mmin +"$ZERO_MIN" 2>/dev/null | head -3 | xargs -r -n1 basename)
    [ -n "$zero" ] && log "ALERT 0-byte datrun FDF(s) for >${ZERO_MIN} min (DAQ hang?): $(echo $zero)"

    avail_gb=$(df -BG --output=avail /mnt/cosmic_data 2>/dev/null | tail -1 | tr -dc '0-9')
    [ "${avail_gb:-0}" -lt "$DISK_MIN_GB" ] && log "ALERT disk low: ${avail_gb}G left on /mnt/cosmic_data"

    hv_ts=$(find "$RUN_DIR" -name hv_monitor.csv -printf '%T@\n' 2>/dev/null | sort -n | tail -1)
    if [ -n "$hv_ts" ]; then
        hv_min=$(( (now - ${hv_ts%.*}) / 60 ))
        [ "$hv_min" -ge "$HV_STALE_MIN" ] && log "ALERT hv_monitor.csv not updated for ${hv_min} min"
    fi

    subrun=$(echo "$pane" | grep -oE 'subrun=[^ ]+' | tail -1 | cut -d= -f2)
    if [ -n "$subrun" ] && [ "$subrun" != "$last_subrun" ]; then
        log "SUBRUN $subrun started"
        last_subrun=$subrun
    fi
    mesh=$(tmux capture-pane -J -t hv_control -p 2>/dev/null | grep 'Slot 1 Channel 0:' | tail -1 | sed 's/.*v mon=/v=/')
    log "OK subrun=${subrun:-?} datrun_fdfs=$nfdf newest_fdf_age=${age_min}min disk_free=${avail_gb:-?}G mesh(${mesh:-?})"
    sleep "$INTERVAL"
done
