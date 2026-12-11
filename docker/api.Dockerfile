FROM python:3.11-slim
WORKDIR /opt/project
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
CMD ["uvicorn", "tb_prioritisation.api.main:application", "--host", "0.0.0.0", "--port", "8000"]
