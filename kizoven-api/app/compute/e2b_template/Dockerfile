FROM e2bdev/base:latest

ENV DEBIAN_FRONTEND=noninteractive

# Install media tools (ffmpeg + libass), Node.js (yt-dlp JS runtime), and multi-language fonts
RUN apt-get update -qq && \
    apt-get install -y -qq --no-install-recommends \
        ffmpeg \
        nodejs \
        fontconfig \
        fonts-lato \
        fonts-liberation2 \
        fonts-dejavu-core \
        fonts-noto-core \
        fonts-noto-cjk \
        ca-certificates \
        curl && \
    fc-cache -f -v && \
    rm -rf /var/lib/apt/lists/*

# Install Python packages required by Muscle & Control blocks inside E2B
RUN pip install --no-cache-dir \
        yt-dlp \
        opencv-python-headless \
        numpy \
        boto3 \
        pydantic \
        pydantic-settings \
        httpx

# Bundle OpenCV YuNet ONNX face detection model inside the sandbox image
RUN mkdir -p /opt/autoclipper/models && \
    curl -fsSL -o /opt/autoclipper/models/face_detection_yunet_2023mar.onnx \
        https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx
