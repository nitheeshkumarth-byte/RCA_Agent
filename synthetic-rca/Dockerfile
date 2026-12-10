FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py workflow.py sandbox.py knowledge.py postgres_store.py workbench_ui.py ./
COPY telemetry.py rca_model.py rca-model.json ./
USER 10001:10001
