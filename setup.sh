#!/bin/bash
# Creates a virtual environment and installs the libraries.
# Debian and Ubuntu refuse to install into the system Python (PEP 668), so a virtual
# environment is not optional there.
#
#   ./setup.sh
#   source .venv/bin/activate
set -e
cd "$(dirname "$0")"

if ! python3 -m venv --help >/dev/null 2>&1; then
    echo "python3-venv is not installed. Install it first:"
    echo "    sudo apt install python3-venv python3-full"
    exit 1
fi

if [ ! -d .venv ]; then
    echo "Creating the virtual environment in .venv"
    python3 -m venv .venv
fi

echo "Installing the libraries (this takes a few minutes: geopandas pulls in GDAL)"
./.venv/bin/pip install --quiet --upgrade pip
./.venv/bin/pip install --quiet -r requirements.txt
# Install the project itself, so `python -m tb_prioritisation...` finds src/.
./.venv/bin/pip install --quiet -e .

echo
echo "Done. Activate it with:"
echo "    source .venv/bin/activate"
echo
echo "Then check it works:"
echo "    pytest"
