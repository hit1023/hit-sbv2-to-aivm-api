# m-1 (GPU) 本番用 — 完全独立型
FROM runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg git && \
    rm -rf /var/lib/apt/lists/*

COPY requirements-converter.txt /requirements-converter.txt
# Keep the torch stack of the base image: an unpinned upgrade breaks torchvision/torchaudio
RUN pip freeze | grep -E '^(torch|torchvision|torchaudio)==' > /constraints.txt
RUN pip install --no-cache-dir -c /constraints.txt -r /requirements-converter.txt

RUN git clone --depth 1 https://github.com/litagin02/Style-Bert-VITS2.git /workspace

# BERT モデルをビルド時にダウンロード
RUN pip install --no-cache-dir -c /constraints.txt huggingface_hub && \
    python -c "\
from huggingface_hub import snapshot_download; \
snapshot_download('ku-nlp/deberta-v2-large-japanese-char-wwm', \
    local_dir='/workspace/bert/deberta-v2-large-japanese-char-wwm', \
    ignore_patterns=['*.msgpack','flax_model*','tf_model*'])"

RUN pip install --no-cache-dir -c /constraints.txt fastapi "uvicorn[standard]" aivmlib==1.2.2 pillow

RUN mkdir -p /app /output
WORKDIR /app
COPY main.py .

EXPOSE 8080
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
