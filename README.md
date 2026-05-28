# hit-sbv2-to-aivm-api

Style-Bert-VITS2 (SBV2) の学習済みモデルを AivisSpeech 用の `.aivmx` 形式に変換する REST API サーバーです。

## 概要

- SBV2 モデル（`.safetensors`）を ONNX 経由で `.aivmx` に変換
- FastAPI + asyncio による非同期変換処理（GPU を使用）
- API キー認証・IP ベースのレート制限による GPU 乱用防止
- 変換済みファイルは `/output` に保存、ダウンロード API で取得可能

## 必要環境

- Docker + Docker Compose
- NVIDIA GPU + nvidia-container-toolkit

## セットアップ

### 1. `.env` ファイルを作成

```bash
cp .env.example .env
```

`.env` を編集：

```env
# SBV2 モデルの model_assets ディレクトリへのパス
MODELS_DIR=/home/mm/voice/sbv2/model_assets

# API キー（必ず変更してください）
API_KEY=your-secret-api-key-here

# CORS 許可オリジン（* で全許可、本番環境では絞ること）
CORS_ORIGINS=*

# レート制限（GPU 乱用防止）
RATE_LIMIT_REQUESTS=5    # 1IP あたりの最大リクエスト数
RATE_LIMIT_WINDOW=3600   # 制限ウィンドウ（秒）= 1時間
```

### 2. 起動

```bash
bash run.sh
```

メニューから `1`（更新 & 起動）または `2`（ビルド & 起動）を選択。

初回ビルドは Style-Bert-VITS2 のクローンと依存関係のインストールがあるため **数分かかります**。

## run.sh メニュー

| 番号 | 操作 |
|------|------|
| 1 | 更新 & 起動（`git pull` → ビルド → 起動） |
| 2 | ビルド & 起動 |
| 3 | 起動（`up -d`） |
| 4 | 再起動 |
| 5 | 停止 |
| 6 | ログ表示 |
| 7 | 状態確認 |
| 8 | output クリア（変換済み `.aivmx` を削除） |

## API エンドポイント

すべてのエンドポイントにリクエストヘッダー `X-API-Key: <APIキー>` が必要です。

### `GET /health`
死活確認。

```bash
curl -H "X-API-Key: your-key" http://localhost:8080/health
```

### `GET /api/models`
`MODELS_DIR` 配下のモデル一覧を返します。

```json
{
  "models": [
    {
      "dir_name": "my_model_v1",
      "has_config": true,
      "has_style_vectors": true,
      "speakers": ["話者A"],
      "architecture": "Style-Bert-VITS2 (JP-Extra)"
    }
  ]
}
```

### `POST /api/convert`
モデルを `.aivmx` に変換します。変換には GPU を使用するため **数分かかる場合があります**。

**リクエストボディ：**

```json
{
  "model_dir": "my_model_v1",
  "output_filename": "my_model_v1",
  "model_name": "私のモデル",
  "description": "説明文（省略可）",
  "creators": ["山田太郎"],
  "architecture": "Style-Bert-VITS2 (JP-Extra)",
  "speakers": [
    {
      "name": "話者A",
      "local_id": 0,
      "styles": [
        { "name": "ニュートラル", "local_id": 0 }
      ]
    }
  ]
}
```

**レスポンス：**

```json
{
  "filename": "my_model_v1.aivmx",
  "download_url": "/api/download/my_model_v1.aivmx",
  "size_mb": 123.4
}
```

### `GET /api/download/{filename}`
変換済みファイルをダウンロードします。

```bash
curl -H "X-API-Key: your-key" \
  http://localhost:8080/api/download/my_model_v1.aivmx \
  -o my_model_v1.aivmx
```

## モデルディレクトリ構成

`MODELS_DIR` 配下の各サブディレクトリが1モデルとして認識されます。

```
model_assets/
├── my_model_v1/
│   ├── *.safetensors   # 必須
│   ├── config.json     # 必須（話者情報）
│   └── style_vectors.npy
└── another_model/
    └── ...
```

## ポート

| ポート | 用途 |
|--------|------|
| `8080` | API サーバー |
