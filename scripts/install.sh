#!/usr/bin/env bash
# Sets up (or removes) the cron job that runs scripts/commit.sh five times a day.
set -euo pipefail

REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
COMMIT_SCRIPT="$REPO_DIR/scripts/commit.sh"
CONFIG_FILE="$REPO_DIR/.notebot.env"
LOG_FILE="$REPO_DIR/logs/notebot.log"
MARKER="# notebot:$REPO_DIR"

HOURS="9,12,15,18,21"
MINUTE="0"
SSH_KEY=""
ACTION="install"
CHECK_SSH=1

log() { printf '%s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<EOF
Usage: scripts/install.sh [options]

Installs a cron job that writes, commits and pushes a random note.

  --hours LIST       hours to run at, comma separated (default: $HOURS)
  --minute N         minute past the hour (default: $MINUTE)
  --key PATH         SSH private key cron should use for GitHub
  --skip-ssh-check   don't test the SSH connection before installing
  --uninstall        remove the cron job
  -h, --help         show this help
EOF
}

parse_args() {
    while (( $# )); do
        case "$1" in
            --hours) HOURS="${2:-}"; shift 2 || die "--hours needs a value" ;;
            --minute) MINUTE="${2:-}"; shift 2 || die "--minute needs a value" ;;
            --key) SSH_KEY="${2:-}"; shift 2 || die "--key needs a value" ;;
            --skip-ssh-check) CHECK_SSH=0; shift ;;
            --uninstall) ACTION="uninstall"; shift ;;
            -h | --help) usage; exit 0 ;;
            *) usage >&2; exit 2 ;;
        esac
    done
}

validate_schedule() {
    [[ "$MINUTE" =~ ^[0-9]{1,2}$ ]] && (( 10#$MINUTE <= 59 )) || die "minute must be 0-59, got '$MINUTE'"
    [[ "$HOURS" =~ ^[0-9]{1,2}(,[0-9]{1,2})*$ ]] || die "hours must look like 9,12,15,18,21, got '$HOURS'"
    local hour seen=","
    for hour in ${HOURS//,/ }; do
        (( 10#$hour <= 23 )) || die "hour $hour is not between 0 and 23"
        [[ "$seen" != *",$((10#$hour)),"* ]] || die "hour $hour is listed twice"
        seen+="$((10#$hour)),"
    done
    # cron treats % as a newline, so a path with one in it would break the job line.
    [[ "$REPO_DIR" != *%* ]] || die "the repo path contains '%', which cron can't handle; move the repo"
}

require_tools() {
    local tool
    for tool in git python3 flock; do
        command -v "$tool" >/dev/null || die "'$tool' is not installed"
    done
    command -v crontab >/dev/null \
        || die "'crontab' is not installed. On Fedora: sudo dnf install cronie && sudo systemctl enable --now crond"
    if command -v systemctl >/dev/null \
        && ! systemctl is-active --quiet crond 2>/dev/null \
        && ! systemctl is-active --quiet cron 2>/dev/null; then
        warn "the cron service doesn't look like it's running (try: sudo systemctl enable --now crond)"
    fi
}

# The project is installed over git+SSH. If the clone came from an HTTPS
# GitHub URL, switch it to the SSH form so pushes never ask for a password.
ensure_ssh_remote() {
    local url
    url="$(git -C "$REPO_DIR" remote get-url origin 2>/dev/null)" || die "this repo has no 'origin' remote"
    if [[ "$url" == git@*:* || "$url" == ssh://* ]]; then
        return 0
    fi
    if [[ "$url" =~ ^https://([^@/]+@)?github\.com/(.+)$ ]]; then
        local ssh_url="git@github.com:${BASH_REMATCH[2]%.git}.git"
        git -C "$REPO_DIR" remote set-url origin "$ssh_url"
        log "Switched origin from $url to $ssh_url"
        return 0
    fi
    die "origin is '$url'; clone the repo over SSH (git@github.com:you/repo.git) and try again"
}

save_ssh_key() {
    [[ -n "$SSH_KEY" ]] || return 0
    [[ -f "$SSH_KEY" ]] || die "SSH key '$SSH_KEY' does not exist"
    SSH_KEY="$(realpath -- "$SSH_KEY")"
    printf 'NOTES_SSH_KEY=%q\n' "$SSH_KEY" >"$CONFIG_FILE"
    chmod 600 "$CONFIG_FILE"
    log "Cron will use the SSH key $SSH_KEY"
}

# Cron has no ssh-agent, so test the connection the same way cron will see it.
# The script is run through bash so it works even if the exec bit got lost.
check_ssh() {
    (( CHECK_SSH )) || return 0
    env -u SSH_AUTH_SOCK bash "$COMMIT_SCRIPT" --check \
        || die "the push check failed (see above). If it's SSH, the key may need a passphrase cron can't type: use --key PATH, or see the README"
}

update_crontab() {
    local current job
    current="$(crontab -l 2>/dev/null || true)"
    job="$MINUTE $HOURS * * * bash $(printf '%q' "$COMMIT_SCRIPT") >> $(printf '%q' "$LOG_FILE") 2>&1 $MARKER"
    {
        # Keep every other job, drop our old line (matched by the marker at the end).
        [[ -z "$current" ]] || printf '%s\n' "$current" \
            | awk -v marker="$MARKER" 'substr($0, length($0) - length(marker) + 1) != marker'
        [[ "$ACTION" != "install" ]] || printf '%s\n' "$job"
    } | crontab -
}

main() {
    parse_args "$@"
    if [[ "$ACTION" == "uninstall" ]]; then
        command -v crontab >/dev/null || die "'crontab' is not installed, so there is nothing to remove"
        update_crontab
        log "Removed the notebot cron job for $REPO_DIR"
        return 0
    fi

    validate_schedule
    require_tools
    ensure_ssh_remote
    save_ssh_key
    check_ssh
    mkdir -p "$(dirname -- "$LOG_FILE")"
    update_crontab

    log "Installed: runs at minute $MINUTE of hours $HOURS, every day."
    log "Log file:  $LOG_FILE"
    log "Run once now with: bash $COMMIT_SCRIPT"
}

main "$@"
