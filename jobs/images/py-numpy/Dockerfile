# Allowlisted batch image: shanidar/py-numpy:1
# Build: docker build -t shanidar/py-numpy:1 jobs/images/py-numpy
FROM python:3.12-slim
RUN pip install --no-cache-dir numpy==2.* && useradd -u 10001 -m runner
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY train.py /app/train.py
USER 10001
WORKDIR /app
