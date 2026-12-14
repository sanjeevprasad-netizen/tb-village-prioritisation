#!/bin/bash
# Runs Airflow on this machine, without Docker, against the PostgreSQL in .env.
#
#   ./run_airflow_locally.sh
#
# Airflow gets a virtual environment of its own (.venv-airflow), separate from .venv. That is not
# tidiness: Airflow pins SQLAlchemy, Flask, pendulum and a long tail of shared libraries to exact
# versions, and installing it beside the analysis stack is how the Docker image broke earlier.
#
# Metadata goes in a SQLite file under .airflow/, not in PostgreSQL. Airflow only keeps its own
# bookkeeping there - task states, run history - and SQLite is enough for a single machine. The
# project's own data still goes to the PostgreSQL that .env points at, through the tasks.
set -e
cd "$(dirname "$0")"
PROJECT_ROOT="$(pwd)"

AIRFLOW_VERSION="2.10.5"
AIRFLOW_VENV=".venv-airflow"
PYTHON_FOR_AIRFLOW="${PYTHON_FOR_AIRFLOW:-python3}"

if ! command -v "$PYTHON_FOR_AIRFLOW" >/dev/null 2>&1; then
    echo "$PYTHON_FOR_AIRFLOW was not found." >&2
    exit 1
fi

python_version="$("$PYTHON_FOR_AIRFLOW" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
case "$python_version" in
    3.8|3.9|3.10|3.11|3.12) ;;
    *)
        echo "Airflow $AIRFLOW_VERSION supports Python 3.8 to 3.12, and this is $python_version."
        echo
        echo "Install a supported one and point this script at it:"
        echo "    sudo apt install python3.12 python3.12-venv"
        echo "    PYTHON_FOR_AIRFLOW=python3.12 ./run_airflow_locally.sh"
        exit 1
        ;;
esac

if [ ! -d "$AIRFLOW_VENV" ]; then
    echo "Creating $AIRFLOW_VENV on Python $python_version"
    "$PYTHON_FOR_AIRFLOW" -m venv "$AIRFLOW_VENV"

    constraints="https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${python_version}.txt"
    echo "Installing Airflow $AIRFLOW_VERSION (a few minutes)"
    "$AIRFLOW_VENV/bin/pip" install --quiet --upgrade pip
    "$AIRFLOW_VENV/bin/pip" install --quiet "apache-airflow==${AIRFLOW_VERSION}" --constraint "$constraints"

    # apache-airflow is named again so its pins join this resolution. Without it pip will install
    # a library version Airflow forbids, warn, and exit 0, leaving an Airflow that dies on import.
    echo "Installing the analysis libraries the tasks need"
    "$AIRFLOW_VENV/bin/pip" install --quiet -r requirements.txt "apache-airflow==${AIRFLOW_VERSION}"
    "$AIRFLOW_VENV/bin/pip" install --quiet -e .
fi

export PATH="$PROJECT_ROOT/$AIRFLOW_VENV/bin:$PATH"
export AIRFLOW_HOME="$PROJECT_ROOT/.airflow"
export AIRFLOW__CORE__DAGS_FOLDER="$PROJECT_ROOT/dags"
export AIRFLOW__CORE__LOAD_EXAMPLES=False
export TB_PROJECT_ROOT="$PROJECT_ROOT"
export PYTHONPATH="$PROJECT_ROOT/src:$PROJECT_ROOT"

# The tasks read the database from PG* exactly as the command-line runners do.
if [ -f .env ]; then
    set -a
    . ./.env
    set +a
else
    echo "No .env found. Copy .env.example to .env and fill in the password first." >&2
    exit 1
fi

echo
echo "Airflow home:  $AIRFLOW_HOME"
echo "DAGs folder:   $AIRFLOW__CORE__DAGS_FOLDER"
echo "Database:      ${PGUSER}@${PGHOST}:${PGPORT}/${PGDATABASE}"
echo
echo "Starting. The admin password is printed below and saved in"
echo "$AIRFLOW_HOME/standalone_admin_password.txt"
echo
exec "$AIRFLOW_VENV/bin/airflow" standalone
