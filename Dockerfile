FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && mkdir -p /state \
    && chown 10001:10001 /state
COPY app.py workflow.py sandbox.py sandbox_service.py knowledge.py ./
COPY templates/ templates/
COPY static/ static/
USER 10001:10001
