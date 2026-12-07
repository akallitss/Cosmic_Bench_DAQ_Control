#!/bin/bash
# Start (or restart) the EOS backup watcher in the `backup_watcher` tmux session.
#   bash bash_scripts/start_backup.sh
# If there is no valid CERN Kerberos ticket it asks for the CERN password once
# (kinit -r 5d); the watcher then renews the ticket every hour for up to 5 days.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_DIR" || exit 1
PRINCIPAL="akallits@CERN.CH"

# Same KRB5_CONFIG as backup_watcher.py sets for itself, so kinit here and
# kinit -R in the watcher use the same credential cache.
KRB5_CONFIG="$REPO_DIR/config/krb5_cern.conf"
[ -f /etc/krb5.conf ] && KRB5_CONFIG="$KRB5_CONFIG:/etc/krb5.conf"
export KRB5_CONFIG
export PATH="$HOME/bin:$PATH"

for tool in xrdcp xrdfs kinit; do
    command -v "$tool" >/dev/null || { echo "❌ $tool not found in PATH (see backup_config.py)"; exit 1; }
done

if ! klist -s 2>/dev/null; then
    echo "No valid Kerberos ticket — kinit $PRINCIPAL (CERN password):"
    kinit -r 5d "$PRINCIPAL" || exit 1
fi
klist | head -5

python backup_config.py || exit 1

if tmux has-session -t backup_watcher 2>/dev/null; then
    tmux kill-session -t backup_watcher
    sleep 1
fi
bash_scripts/start_tmux.sh backup_watcher \
    "cd $REPO_DIR && export KRB5_CONFIG=$KRB5_CONFIG && python backup_watcher.py config/backup_config.json" 5000
