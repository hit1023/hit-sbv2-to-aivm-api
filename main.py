import asyncio
import base64
import json
import os
import shutil
import tempfile
import time
import uuid
from collections import defaultdict
from io import BytesIO
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from PIL import Image
from pydantic import BaseModel

app = FastAPI(title="SBV2 → AIVMX 変換 API")

MODELS_DIR = Path(os.getenv("MODELS_DIR", "/models"))
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "/output"))
SBV2_DIR = Path("/workspace")
API_KEY = os.getenv("API_KEY", "")
CORS_ORIGINS = os.getenv("CORS_ORIGINS", "*").split(",")
# GPU の乱用防止: 変換リクエストは1IPあたり最大N回/時間
RATE_LIMIT_REQUESTS = int(os.getenv("RATE_LIMIT_REQUESTS", "5"))
RATE_LIMIT_WINDOW = int(os.getenv("RATE_LIMIT_WINDOW", "3600"))

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

# ---- シンプルなインメモリレート制限 ----
_rate_store: dict[str, list[float]] = defaultdict(list)

def check_rate_limit(ip: str) -> bool:
    now = time.monotonic()
    window_start = now - RATE_LIMIT_WINDOW
    _rate_store[ip] = [t for t in _rate_store[ip] if t > window_start]
    if len(_rate_store[ip]) >= RATE_LIMIT_REQUESTS:
        return False
    _rate_store[ip].append(now)
    return True

# ---- APIキー検証 ----
def verify_api_key(request: Request) -> None:
    if not API_KEY:
        return  # API_KEY 未設定なら認証スキップ（開発時）
    key = request.headers.get("X-API-Key", "")
    if key != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")

def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"

# ---- ユーティリティ ----
def make_default_icon() -> str:
    img = Image.new("RGB", (512, 512), color=(200, 200, 200))
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return f"data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode()}"


# ---- エンドポイント ----

@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/api/models")
async def list_models(request: Request):
    verify_api_key(request)

    if not MODELS_DIR.exists():
        return {"models": [], "error": f"モデルディレクトリ {MODELS_DIR} が存在しません"}

    models = []
    for d in sorted(MODELS_DIR.iterdir()):
        if not d.is_dir():
            continue
        safetensors_files = list(d.glob("*.safetensors"))
        if not safetensors_files:
            continue

        info = {
            "dir_name": d.name,
            "safetensors": safetensors_files[0].name,
            "has_config": (d / "config.json").exists(),
            "has_style_vectors": (d / "style_vectors.npy").exists(),
            "speakers": [],
            "architecture": "Style-Bert-VITS2 (JP-Extra)",
        }

        config_path = d / "config.json"
        if config_path.exists():
            try:
                with open(config_path) as f:
                    cfg = json.load(f)
                spk2id = cfg.get("data", {}).get("spk2id", {})
                info["speakers"] = list(spk2id.keys())
                if cfg.get("model_type") == "Style-Bert-VITS2":
                    info["architecture"] = "Style-Bert-VITS2"
            except Exception:
                pass

        models.append(info)

    return {"models": models}


class StyleInput(BaseModel):
    name: str
    local_id: int

class SpeakerInput(BaseModel):
    name: str
    local_id: int
    styles: list[StyleInput]

class ConvertRequest(BaseModel):
    model_dir: str
    output_filename: str = ""
    model_name: str
    description: str = ""
    creators: list[str] = []
    architecture: str = "Style-Bert-VITS2 (JP-Extra)"
    speakers: list[SpeakerInput]


@app.post("/api/convert")
async def convert(req: ConvertRequest, request: Request):
    verify_api_key(request)

    ip = get_client_ip(request)
    if not check_rate_limit(ip):
        raise HTTPException(
            status_code=429,
            detail=f"レート制限に達しました。{RATE_LIMIT_WINDOW // 60}分あたり{RATE_LIMIT_REQUESTS}回まで変換できます。"
        )

    from aivmlib import read_aivmx_metadata, write_aivmx_metadata
    from aivmlib.schemas.aivm_manifest import (
        AivmManifest, AivmManifestSpeaker, AivmManifestSpeakerStyle, ModelArchitecture,
    )

    model_path = MODELS_DIR / req.model_dir
    if not model_path.exists():
        raise HTTPException(404, f"モデルディレクトリが見つかりません: {req.model_dir}")

    safetensors_files = list(model_path.glob("*.safetensors"))
    if not safetensors_files:
        raise HTTPException(400, "safetensors ファイルが見つかりません")

    if not req.speakers:
        raise HTTPException(400, "話者を1人以上設定してください")
    for spk in req.speakers:
        if not spk.styles:
            raise HTTPException(400, f"話者「{spk.name}」にスタイルを1つ以上設定してください")

    safe_stem = Path(
        req.output_filename.strip() if req.output_filename.strip() else req.model_dir
    ).stem.replace("/", "_").replace("..", "_")
    output_name = f"{safe_stem}.aivmx"
    output_path = OUTPUT_DIR / output_name

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_model_dir = Path(tmp_dir) / req.model_dir
        shutil.copytree(model_path, tmp_model_dir)
        safetensors_tmp = list(tmp_model_dir.glob("*.safetensors"))[0]

        proc = await asyncio.create_subprocess_exec(
            "python", str(SBV2_DIR / "convert_onnx.py"),
            "--model", str(safetensors_tmp),
            "--aivmx",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(SBV2_DIR),
        )
        stdout, stderr = await proc.communicate()

        if proc.returncode != 0:
            raise HTTPException(500, f"ONNX変換エラー:\n{stderr.decode()}")

        aivmx_files = list(tmp_model_dir.glob("*.aivmx"))
        if not aivmx_files:
            raise HTTPException(500, f"変換後の .aivmx が見つかりません\n{stdout.decode()}\n{stderr.decode()}")

        with open(aivmx_files[0], "rb") as f:
            aivm_metadata = read_aivmx_metadata(f)

        default_icon = make_default_icon()
        arch_enum = (
            ModelArchitecture.StyleBertVITS2JPExtra
            if "JP-Extra" in req.architecture
            else ModelArchitecture.StyleBertVITS2
        )

        aivm_metadata.manifest = AivmManifest(
            manifest_version="1.0",
            name=req.model_name,
            description=req.description,
            creators=[c for c in req.creators if c.strip()],
            model_architecture=arch_enum,
            model_format=aivm_metadata.manifest.model_format,
            training_epochs=aivm_metadata.manifest.training_epochs,
            training_steps=aivm_metadata.manifest.training_steps,
            uuid=aivm_metadata.manifest.uuid,
            version=aivm_metadata.manifest.version,
            speakers=[
                AivmManifestSpeaker(
                    name=spk.name,
                    icon=default_icon,
                    supported_languages=["ja"],
                    uuid=uuid.uuid4(),
                    local_id=spk.local_id,
                    styles=[
                        AivmManifestSpeakerStyle(name=s.name, local_id=s.local_id)
                        for s in spk.styles
                    ],
                )
                for spk in req.speakers
            ],
        )

        with open(aivmx_files[0], "rb") as f:
            updated_bytes = write_aivmx_metadata(f, aivm_metadata)
        with open(output_path, "wb") as f:
            f.write(updated_bytes)

    size_mb = round(output_path.stat().st_size / (1024 * 1024), 1)
    return {"filename": output_name, "download_url": f"/api/download/{output_name}", "size_mb": size_mb}


@app.post("/api/transcribe")
async def transcribe(
    request: Request,
    file: UploadFile = File(...),
    model: str = "large-v3",
    language: str = "ja",
):
    verify_api_key(request)

    from faster_whisper import WhisperModel

    allowed_models = {"tiny", "base", "small", "medium", "large-v2", "large-v3"}
    if model not in allowed_models:
        raise HTTPException(400, f"モデルは {allowed_models} のいずれかを指定してください")

    audio_bytes = await file.read()
    with tempfile.NamedTemporaryFile(suffix=Path(file.filename or "audio.wav").suffix, delete=False) as tmp:
        tmp.write(audio_bytes)
        tmp_path = tmp.name

    try:
        whisper = WhisperModel(model, device="cuda", compute_type="float16")
        segments, info = whisper.transcribe(
            tmp_path,
            language=language or None,
            beam_size=5,
        )
        text = "".join(seg.text for seg in segments).strip()
        detected_lang = info.language
    finally:
        Path(tmp_path).unlink(missing_ok=True)

    return {"text": text, "language": detected_lang, "model": model}


@app.get("/api/download/{filename}")
async def download(filename: str, request: Request):
    verify_api_key(request)
    if "/" in filename or ".." in filename:
        raise HTTPException(400, "不正なファイル名")
    path = OUTPUT_DIR / filename
    if not path.exists():
        raise HTTPException(404, "ファイルが見つかりません")
    return FileResponse(path, filename=filename, media_type="application/octet-stream")
