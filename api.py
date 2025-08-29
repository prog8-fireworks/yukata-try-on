from fastapi import FastAPI, File, UploadFile, HTTPException, Form, BackgroundTasks
from fastapi.responses import JSONResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
import base64
import json
import os
import uuid
import shutil
from pathlib import Path
import tempfile
from PIL import Image
import io
from datetime import datetime
import asyncio
import logging

# VirtualTryOnAPIクラスをインポート
from virtual_tryon import VirtualTryOnAPI

# ログ設定
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Virtual Try-On API",
    description="Google Cloud Virtual Try-On API のWebAPIラッパー",
    version="1.0.0"
)

# CORS設定
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 本番環境では適切に制限する
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# グローバル変数でAPIインスタンスを保持
vton_api = None

@app.on_event("startup")
async def startup_event():
    global vton_api
    try:
        vton_api = VirtualTryOnAPI()
        logger.info("Virtual Try-On API initialized successfully")
    except Exception as e:
        logger.error(f"Failed to initialize Virtual Try-On API: {e}")
        raise

# リクエストモデル
class TryOnRequest(BaseModel):
    sample_count: int = Field(default=1, ge=1, le=4, description="生成する画像の数")
    base_steps: int = Field(default=32, ge=1, description="画像生成のステップ数")
    add_watermark: bool = Field(default=False, description="透かしを追加するか")
    person_generation: str = Field(default="allow_all", description="人物生成モード")
    safety_setting: str = Field(default="block_only_high", description="安全フィルタ")
    seed: Optional[int] = Field(default=None, description="乱数シード")
    output_mime_type: str = Field(default="image/png", description="出力形式")
    compression_quality: Optional[int] = Field(default=None, ge=1, le=100, description="JPEG圧縮品質")

class TryOnResponse(BaseModel):
    success: bool
    message: str
    image_urls: List[str] = []
    job_id: str
    processing_time: float

# ジョブ管理用の簡単なストレージ
jobs_storage = {}

@app.post("/api/v1/try-on", response_model=TryOnResponse)
async def try_on_endpoint(
    background_tasks: BackgroundTasks,
    person_image: UploadFile = File(..., description="人物画像"),
    product_image: UploadFile = File(..., description="商品画像"),
    sample_count: int = Form(1),
    base_steps: int = Form(32),
    add_watermark: bool = Form(False),
    person_generation: str = Form("allow_all"),
    safety_setting: str = Form("block_only_high"),
    seed: Optional[int] = Form(None),
    output_mime_type: str = Form("image/png"),
    compression_quality: Optional[int] = Form(None)
):
    """
    Virtual Try-Onを実行するエンドポイント
    """
    job_id = str(uuid.uuid4())
    start_time = datetime.now()
    
    try:
        # 画像ファイルの検証
        if not person_image.content_type.startswith('image/'):
            raise HTTPException(status_code=400, detail="人物画像は画像ファイルである必要があります")
        if not product_image.content_type.startswith('image/'):
            raise HTTPException(status_code=400, detail="商品画像は画像ファイルである必要があります")
        
        # 一時ディレクトリの作成
        temp_dir = Path(f"./temp/{job_id}")
        temp_dir.mkdir(parents=True, exist_ok=True)
        
        # 画像の保存
        person_path = temp_dir / f"person_{person_image.filename}"
        product_path = temp_dir / f"product_{product_image.filename}"
        
        with open(person_path, "wb") as buffer:
            shutil.copyfileobj(person_image.file, buffer)
        
        with open(product_path, "wb") as buffer:
            shutil.copyfileobj(product_image.file, buffer)
        
        # Virtual Try-On実行
        output_dir = f"./results/{job_id}"
        
        result_paths = vton_api.try_on(
            person_image_path=str(person_path),
            product_image_path=str(product_path),
            output_dir=output_dir,
            sample_count=sample_count,
            base_steps=base_steps,
            add_watermark=add_watermark,
            person_generation=person_generation,
            safety_setting=safety_setting,
            seed=seed,
            output_mime_type=output_mime_type,
            compression_quality=compression_quality
        )
        
        # 結果画像のURLを生成
        image_urls = []
        for path in result_paths:
            # 相対パスからURLパスに変換
            url_path = f"/api/v1/results/{job_id}/{Path(path).name}"
            image_urls.append(url_path)
        
        processing_time = (datetime.now() - start_time).total_seconds()
        
        # ジョブ情報を保存
        jobs_storage[job_id] = {
            "status": "completed",
            "result_paths": result_paths,
            "image_urls": image_urls,
            "created_at": start_time,
            "processing_time": processing_time
        }
        
        # バックグラウンドで一時ファイルを削除
        background_tasks.add_task(cleanup_temp_files, temp_dir)
        
        return TryOnResponse(
            success=True,
            message="Virtual Try-On completed successfully",
            image_urls=image_urls,
            job_id=job_id,
            processing_time=processing_time
        )
        
    except Exception as e:
        logger.error(f"Error in try_on_endpoint: {e}")
        # エラー時もクリーンアップ
        if 'temp_dir' in locals():
            background_tasks.add_task(cleanup_temp_files, temp_dir)
        
        raise HTTPException(status_code=500, detail=f"処理中にエラーが発生しました: {str(e)}")

@app.post("/api/v1/try-on-base64")
async def try_on_base64_endpoint(
    background_tasks: BackgroundTasks,
    person_image: UploadFile = File(..., description="人物画像"),
    product_image: UploadFile = File(..., description="商品画像"),
    sample_count: int = Form(1),
    base_steps: int = Form(32),
    add_watermark: bool = Form(False),
    person_generation: str = Form("allow_all"),
    safety_setting: str = Form("block_only_high"),
    seed: Optional[int] = Form(None),
    output_mime_type: str = Form("image/png"),
    compression_quality: Optional[int] = Form(None)
):
    """
    Virtual Try-Onを実行して画像をBase64で直接返す（急ぎ対応）
    """
    job_id = str(uuid.uuid4())
    start_time = datetime.now()
    
    try:
        # 画像ファイルの検証
        if not person_image.content_type.startswith('image/'):
            raise HTTPException(status_code=400, detail="人物画像は画像ファイルである必要があります")
        if not product_image.content_type.startswith('image/'):
            raise HTTPException(status_code=400, detail="商品画像は画像ファイルである必要があります")
        
        # 一時ディレクトリの作成
        temp_dir = Path(f"./temp/{job_id}")
        temp_dir.mkdir(parents=True, exist_ok=True)
        
        # 画像の保存
        person_path = temp_dir / f"person_{person_image.filename}"
        product_path = temp_dir / f"product_{product_image.filename}"
        
        with open(person_path, "wb") as buffer:
            shutil.copyfileobj(person_image.file, buffer)
        with open(product_path, "wb") as buffer:
            shutil.copyfileobj(product_image.file, buffer)
        
        # Virtual Try-On実行（ローカル保存）
        output_dir = f"./results/{job_id}"
        result_paths = vton_api.try_on(
            person_image_path=str(person_path),
            product_image_path=str(product_path),
            output_dir=output_dir,
            sample_count=sample_count,
            base_steps=base_steps,
            add_watermark=add_watermark,
            person_generation=person_generation,
            safety_setting=safety_setting,
            seed=seed,
            output_mime_type=output_mime_type,
            compression_quality=compression_quality
        )
        
        # 画像をBase64エンコードして返す
        images = []
        for i, path in enumerate(result_paths):
            try:
                with open(path, "rb") as f:
                    img_base64 = base64.b64encode(f.read()).decode('utf-8')
                    
                images.append({
                    "id": i,
                    "filename": Path(path).name,
                    "base64": img_base64,
                    "data_url": f"data:{output_mime_type};base64,{img_base64}",
                    "mime_type": output_mime_type
                })
            except Exception as e:
                logger.error(f"Failed to encode image {path}: {e}")
        
        processing_time = (datetime.now() - start_time).total_seconds()
        
        # 一時的にファイルを保持（後でクリーンアップ）
        background_tasks.add_task(cleanup_temp_files, temp_dir)
        background_tasks.add_task(cleanup_temp_files, Path(output_dir))
        
        return {
            "success": True,
            "message": "Virtual Try-On completed successfully",
            "images": images,
            "job_id": job_id,
            "processing_time": processing_time,
            "image_count": len(images),
            "total_size_mb": sum(len(img["base64"]) for img in images) * 3 / 4 / 1024 / 1024  # Base64サイズ推定
        }
        
    except Exception as e:
        logger.error(f"Error in try_on_base64_endpoint: {e}")
        if 'temp_dir' in locals():
            background_tasks.add_task(cleanup_temp_files, temp_dir)
        
        raise HTTPException(status_code=500, detail=f"処理中にエラーが発生しました: {str(e)}")

@app.get("/api/v1/results/{job_id}/{filename}")
async def get_result_image(job_id: str, filename: str):
    """
    結果画像を取得するエンドポイント
    """
    file_path = Path(f"./results/{job_id}/{filename}")
    
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="画像が見つかりません")
    
    return FileResponse(
        path=file_path,
        media_type="image/png" if filename.endswith('.png') else "image/jpeg",
        filename=filename
    )

@app.get("/api/v1/jobs/{job_id}")
async def get_job_status(job_id: str):
    """
    ジョブの状態を取得するエンドポイント
    """
    if job_id not in jobs_storage:
        raise HTTPException(status_code=404, detail="ジョブが見つかりません")
    
    return jobs_storage[job_id]

@app.get("/api/v1/health")
async def health_check():
    """
    ヘルスチェックエンドポイント
    """
    return {"status": "healthy", "timestamp": datetime.now().isoformat()}

def cleanup_temp_files(directory: Path):
    """
    一時ファイルを削除するバックグラウンドタスク
    """
    try:
        if directory.exists():
            shutil.rmtree(directory)
            logger.info(f"Cleaned up temporary directory: {directory}")
    except Exception as e:
        logger.error(f"Failed to cleanup {directory}: {e}")

if __name__ == "__main__":
    import uvicorn
    
    # 必要なディレクトリを作成
    os.makedirs("./temp", exist_ok=True)
    os.makedirs("./results", exist_ok=True)
    
    uvicorn.run(
        "api:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        log_level="info"
    )