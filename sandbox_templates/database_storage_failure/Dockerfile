FROM python:3.12-slim
RUN pip install --no-cache-dir pytest
COPY test_storage.py /fixture.py
USER 65534
ENTRYPOINT ["python","-IB","/fixture.py"]
