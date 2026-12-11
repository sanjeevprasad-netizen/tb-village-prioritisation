FROM apache/airflow:2.10.5-python3.11
USER airflow
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
WORKDIR /opt/project
CMD ["bash", "-c", "airflow db migrate && airflow standalone"]
