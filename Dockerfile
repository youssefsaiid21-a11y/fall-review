FROM python:3.12-slim-bookworm
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libstdc++6 libgomp1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY vision.py detector.py main.py ./
COPY models/pose.onnx models/pose.onnx
ENV PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
RUN python -c "from vision import Pose; import detector; Pose()"
ENTRYPOINT ["python","main.py"]
