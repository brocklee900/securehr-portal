FROM python:3.12-slim
# Install Debian's security fixes that are newer than the base image, so the image scan in CI
# (Trivy, HIGH/CRITICAL with a fix available) does not wait for the base image to be republished.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN useradd -m app && chown -R app /srv
USER app
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
