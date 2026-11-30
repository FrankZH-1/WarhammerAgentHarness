#!/bin/sh
set -eu

script=$0
while :; do
    script_dir=$(CDPATH= cd -P -- "$(dirname -- "$script")" && pwd -P)
    script="$script_dir/$(basename -- "$script")"
    [ -L "$script" ] || break
    link=$(readlink "$script")
    case "$link" in
        /*) script=$link ;;
        *) script="$script_dir/$link" ;;
    esac
done
repo_root=$(CDPATH= cd -P -- "$script_dir/../../../.." && pwd -P)
export PYTHONDONTWRITEBYTECODE=1
export PYTHONSAFEPATH=1
export PYTHONPATH="$repo_root${PYTHONPATH:+:$PYTHONPATH}"
exec "$repo_root/.venv/bin/python" -m arena "$@"
