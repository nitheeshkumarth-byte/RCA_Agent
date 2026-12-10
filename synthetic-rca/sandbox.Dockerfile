FROM pgvector/pgvector:pg17
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-psycopg \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY sandbox.py sandbox_service.py ./
USER postgres
ENTRYPOINT []
CMD ["python3", "sandbox_service.py"]
