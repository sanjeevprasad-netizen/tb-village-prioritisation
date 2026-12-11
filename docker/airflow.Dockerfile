FROM apache/airflow:2.10.5-python3.11
USER airflow
# --chown is required: the build runs as the airflow user, but COPY writes as root by default,
# and a requirements.txt that arrives without world-read gives "Permission denied" at pip time.
COPY --chown=airflow:root requirements.txt /tmp/requirements.txt
# apache-airflow is named again on purpose. Without it pip resolves requirements.txt on its
# own and will happily install a version of a shared library that Airflow forbids, printing a
# warning and exiting 0 - leaving an image that builds cleanly and then dies at import time.
# Naming the installed Airflow version makes its pins part of the same resolution, so a
# conflicting requirement fails the build here instead of at container start.
RUN chmod 0644 /tmp/requirements.txt \
    && pip install --no-cache-dir -r /tmp/requirements.txt "apache-airflow==2.10.5"
WORKDIR /opt/project
CMD ["bash", "-c", "airflow db migrate && airflow standalone"]
