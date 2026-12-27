FROM python:3.13-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AWS_EC2_METADATA_DISABLED=true
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY media.py publisher.py ./
USER 65532:65532
CMD ["python", "/app/media.py", "serve"]
