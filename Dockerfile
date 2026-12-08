FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# mount state.json + .env, e.g.:
# docker run --env-file .env -v $PWD/state.json:/app/state.json -v $PWD/out:/app/out techtube python -m agent.main run
CMD ["python", "-m", "agent.main", "run"]
