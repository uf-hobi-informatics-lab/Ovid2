#!/bin/sh
# Ovid2 installer bootstrap.
#
# The only thing to run by hand: it finds Python 3.11+, puts Ovid2 in a
# private virtual environment, and hands over to `ovid2 install`, which asks
# the rest. Everything after `./install.sh` is passed to `ovid2 install`.
#
#   ./install.sh                         # assisted, asks how to set Ovid2 up
#   ./install.sh --deployment trial --yes  # quick test, no questions
#
# Environment:
#   OVID2_INSTALL_VENV     virtual environment to use  (default ~/.local/share/ovid2/venv)
#   OVID2_INSTALL_SOURCE   what to pip-install          (default: this checkout)
#   OVID2_INSTALL_PYTHON   Python interpreter to use    (default: newest python3.x found)
#   OVID2_INSTALL_UPGRADE  set to 1 to reinstall into an existing environment
set -eu

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
venv=${OVID2_INSTALL_VENV:-"$HOME/.local/share/ovid2/venv"}
source_spec=${OVID2_INSTALL_SOURCE:-"$here"}

say() { printf '%s\n' "ovid2 install: $*"; }
die() { printf '%s\n' "ovid2 install: $*" >&2; exit 1; }

python_ok() {
    "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null
}

find_python() {
    if [ -n "${OVID2_INSTALL_PYTHON:-}" ]; then
        python_ok "$OVID2_INSTALL_PYTHON" || die "$OVID2_INSTALL_PYTHON is not Python 3.11 or newer."
        printf '%s\n' "$OVID2_INSTALL_PYTHON"
        return
    fi
    for candidate in python3.14 python3.13 python3.12 python3.11 python3 python; do
        if command -v "$candidate" >/dev/null 2>&1 && python_ok "$candidate"; then
            command -v "$candidate"
            return
        fi
    done
    die "Python 3.11 or newer was not found. Install it, or set OVID2_INSTALL_PYTHON."
}

if [ ! -x "$venv/bin/python" ]; then
    python=$(find_python)
    say "creating a virtual environment in $venv ($("$python" --version 2>&1))"
    "$python" -m venv "$venv" || die "could not create $venv (is the python3-venv package installed?)"
fi

if [ "${OVID2_INSTALL_UPGRADE:-0}" = 1 ] || ! "$venv/bin/python" -c 'import ovid2, fastapi, duckdb' 2>/dev/null; then
    say "installing Ovid2 from $source_spec (this can take a few minutes)"
    "$venv/bin/python" -m pip install --quiet --upgrade pip
    case $source_spec in
        */* | .) "$venv/bin/python" -m pip install --quiet "$source_spec[web]" ;;
        *) "$venv/bin/python" -m pip install --quiet "$source_spec" ;;
    esac || die "pip could not install Ovid2. See the messages above."
fi

# Lets a developer instance run this checkout (editable) instead of the copy
# installed in the virtual environment above.
export OVID2_INSTALL_CHECKOUT="$here"
exec "$venv/bin/python" -m ovid2.cli install "$@"
