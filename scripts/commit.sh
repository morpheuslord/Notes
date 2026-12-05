#!/usr/bin/env bash
# Writes one random note, commits it and pushes it to GitHub over SSH.
# Cron runs this five times a day; you can run it by hand too.
#
#   scripts/commit.sh           write a note, commit it, push it
#   scripts/commit.sh --check   only check that the SSH remote works without prompts
set -euo pipefail

# Cron starts jobs with a tiny PATH, so make sure the usual places are on it.
export PATH="${PATH:-}:/usr/local/bin:/usr/bin:/bin"

REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_FILE="$REPO_DIR/.notebot.env"

log() { printf '[%s] %s\n' "$(date '+%F %T')" "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }

cd "$REPO_DIR"
if [[ -f "$CONFIG_FILE" ]]; then
    # shellcheck source=/dev/null
    source "$CONFIG_FILE"
fi

NOTES_FILE="${NOTES_FILE:-NOTES.md}"
REMOTE="${NOTES_REMOTE:-origin}"
PUSH_RETRIES="${NOTES_PUSH_RETRIES:-3}"
RETRY_DELAY="${NOTES_RETRY_DELAY:-15}"
BRANCH=""

# The remote has to be SSH, and git must never stop to ask for a password:
# there is nobody around to type it when cron runs this.
use_ssh_remote() {
    local url
    url="$(git remote get-url "$REMOTE" 2>/dev/null)" || die "no '$REMOTE' remote is set up"
    case "$url" in
        git@*:* | ssh://*) ;;
        *) die "remote '$REMOTE' is '$url'; it has to be an SSH URL (scripts/install.sh can switch it)" ;;
    esac
    if [[ -z "${GIT_SSH_COMMAND:-}" ]]; then
        GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=20"
        if [[ -n "${NOTES_SSH_KEY:-}" ]]; then
            GIT_SSH_COMMAND+=" -i $(printf '%q' "$NOTES_SSH_KEY") -o IdentitiesOnly=yes"
        fi
    fi
    export GIT_SSH_COMMAND
}

# Catch up with GitHub first so our push is a plain fast-forward.
# Being offline is fine: the note is still committed and goes out on a later run.
sync_with_remote() {
    if ! git fetch --quiet "$REMOTE"; then
        log "WARN: could not reach '$REMOTE'; the note will be pushed on a later run"
        return 1
    fi
    git rev-parse --verify --quiet "refs/remotes/$REMOTE/$BRANCH" >/dev/null || return 0
    if ! git rev-parse --verify --quiet HEAD >/dev/null; then
        # Brand new local repo, but GitHub already has commits: start from those.
        git checkout --quiet -B "$BRANCH" "$REMOTE/$BRANCH" \
            || die "could not check out $REMOTE/$BRANCH; move the conflicting files out of the way"
    elif ! git rebase --quiet --autostash "$REMOTE/$BRANCH"; then
        git rebase --abort || true
        die "could not rebase onto $REMOTE/$BRANCH; this needs a manual look"
    fi
}

push_with_retries() {
    local attempt
    for (( attempt = 1; attempt <= PUSH_RETRIES; attempt++ )); do
        if git push --quiet -u "$REMOTE" "$BRANCH"; then
            log "pushed to $REMOTE/$BRANCH"
            return 0
        fi
        log "WARN: push attempt $attempt/$PUSH_RETRIES failed"
        if (( attempt < PUSH_RETRIES )); then
            sleep "$RETRY_DELAY"
            sync_with_remote || true
        fi
    done
    die "push failed; the commit stays here and goes out with the next run"
}

main() {
    case "${1:-}" in
        "" | --check) ;;
        *) die "unknown option '$1' (use --check or nothing)" ;;
    esac
    use_ssh_remote

    if [[ "${1:-}" == "--check" ]]; then
        git ls-remote "$REMOTE" >/dev/null \
            || die "cannot reach '$REMOTE' over SSH without a prompt (see 'SSH key for cron' in the README)"
        log "SSH access to '$REMOTE' works"
        return 0
    fi

    # One run at a time, so a slow push can't trip over the next time slot.
    exec 9>"$(git rev-parse --git-path notebot.lock)"
    if ! flock -n 9; then
        log "another run is still going, skipping this one"
        return 0
    fi

    BRANCH="$(git symbolic-ref --quiet --short HEAD)" || die "HEAD is detached; check out a branch first"
    sync_with_remote || true

    local note
    note="$(python3 "$REPO_DIR/notebot.py" --file "$REPO_DIR/$NOTES_FILE")" || die "the note generator failed"
    git add -- "$NOTES_FILE"
    git commit --quiet -m "notes: $(date '+%F %H:%M')" -- "$NOTES_FILE"
    log "wrote $note"

    push_with_retries
}

main "$@"
