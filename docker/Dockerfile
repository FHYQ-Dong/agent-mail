ARG BASE=python:3.11-slim
FROM ${BASE}
COPY wheels /wheels
COPY requirements.txt /requirements.txt
RUN pip install --no-index --find-links=/wheels --require-hashes -r /requirements.txt
COPY --chmod=755 workerd /usr/local/bin/workerd
RUN workerd --version
ENV PYTHONPATH=/app/src:/app PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /state
CMD ["sleep", "infinity"]
