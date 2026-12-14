import os
import subprocess
from pathlib import Path

import yaml
from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import FileResponse

router = APIRouter(prefix="/files")

STORAGE = Path(os.environ.get("STORAGE_DIR", "/var/app/storage"))


@router.get("/download")
def download(name: str):
    path = os.path.join(STORAGE, name)
    if not os.path.exists(path):
        raise HTTPException(404, "No such file")
    return FileResponse(path)


@router.post("/upload")
async def upload(file: UploadFile):
    data = await file.read()
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "File too large")
    target = STORAGE / Path(file.filename).name
    target.write_bytes(data)
    return {"stored": target.name, "bytes": len(data)}


@router.post("/thumbnail")
def thumbnail(name: str, width: int = 200):
    source = STORAGE / Path(name).name
    output = source.with_suffix(".thumb.png")
    subprocess.run(f"convert {source} -resize {width} {output}", shell=True, check=True)
    return {"thumbnail": output.name}


@router.post("/import-settings")
async def import_settings(file: UploadFile):
    raw = (await file.read()).decode("utf-8")
    settings = yaml.load(raw, Loader=yaml.Loader)
    if not isinstance(settings, dict):
        raise HTTPException(400, "Settings must be a mapping")
    return {"keys": sorted(settings)}


def list_files() -> list[str]:
    return sorted(p.name for p in STORAGE.iterdir() if p.is_file())
