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

# Pin byte-identical SIL OFL subtitle fonts inside the E2B template image (matching app/assets/fonts/manifest.json)
RUN mkdir -p /opt/autoclipper/fonts && \
    curl -fsSL -o /opt/autoclipper/fonts/Lato-Black.ttf \
        https://raw.githubusercontent.com/google/fonts/main/ofl/lato/Lato-Black.ttf && \
    curl -fsSL -o /opt/autoclipper/fonts/NotoSans-Bold.ttf \
        https://raw.githubusercontent.com/notofonts/notofonts.github.io/main/fonts/NotoSans/googlefonts/ttf/NotoSans-Bold.ttf && \
    curl -fsSL -o /opt/autoclipper/fonts/NotoSans-Regular.ttf \
        https://raw.githubusercontent.com/notofonts/notofonts.github.io/main/fonts/NotoSans/googlefonts/ttf/NotoSans-Regular.ttf && \
    printf '%s\n' \
        '808c62839c62dbce7de689af7603666fc7f8b81e0df537d8a5212c87580d4337  /opt/autoclipper/fonts/Lato-Black.ttf' \
        '53b53721b1910c7e058c4f012126b41273d493b04d69c1ac50924f7eff8e8039  /opt/autoclipper/fonts/NotoSans-Bold.ttf' \
        '97eaf07030b89da4eceace86b12f4d7debb3cb212082c3938803eac7111221c9  /opt/autoclipper/fonts/NotoSans-Regular.ttf' \
        | sha256sum -c -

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
