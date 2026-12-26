from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import secrets
import threading
import time
import urllib.request
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = BASE_DIR / "uploads"
BOXES_FILE = DATA_DIR / "boxes.json"
CONFIG_FILE = DATA_DIR / "config.json"

DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

MAX_UPLOAD_BYTES = 30 * 1024 * 1024  # 30 MB
ALLOWED_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif", ".bmp"}
CONTENT_TYPE_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/heic": ".heic",
    "image/heif": ".heif",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
}

STATE_LOCK = threading.RLock()


def _load_config_unlocked() -> dict[str, Any]:
    if CONFIG_FILE.exists():
        try:
            cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(cfg, dict):
                return cfg
        except Exception:
            pass
    return {}


def _save_config_unlocked(cfg: dict[str, Any]) -> None:
    tmp = DATA_DIR / f".config_{uuid.uuid4().hex}.tmp"
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG_FILE)


def load_or_create_admin_key() -> str:
    env_key = os.environ.get("ADMIN_KEY", "").strip()
    if env_key:
        return env_key
    cfg = _load_config_unlocked()
    if cfg.get("admin_key"):
        return str(cfg["admin_key"])
    key = secrets.token_urlsafe(12)
    cfg["admin_key"] = key
    _save_config_unlocked(cfg)
    return key


EASTER_EGGS: dict[str, dict[str, str]] = {
    "muahehehe": {
        "id": "muahehehe",
        "label": "easter egg muahehehe",
        "icon": "😈",
        "trigger": "on_last_upload",
        "image_url": "/static/easter-egg.jpg",
        "message": "box cuối gòi, các con vợ tuyệt với lắm hehe - sent by SCSL",
    },
    "sigma_worf": {
        "id": "sigma_worf",
        "label": "sigma worf",
        "icon": "🐺",
        "trigger": "instant",
        "image_url": "/static/sigma-worf.jpg",
        "message": "sigma worf",
    },
}


def get_easter_eggs_state() -> dict[str, dict[str, Any]]:
    with STATE_LOCK:
        cfg = _load_config_unlocked()
        saved = cfg.get("easter_eggs")
        if not isinstance(saved, dict):
            saved = {}
        result: dict[str, dict[str, Any]] = {}
        for egg_id, meta in EASTER_EGGS.items():
            entry = saved.get(egg_id) if isinstance(saved.get(egg_id), dict) else {}
            if egg_id == "muahehehe" and not entry and "easter_egg_enabled" in cfg:
                enabled = bool(cfg.get("easter_egg_enabled", False))
                version = int(cfg.get("easter_egg_version", 0))
                fired = False
            else:
                enabled = bool(entry.get("enabled", False))
                version = int(entry.get("version", 0))
                fired = bool(entry.get("fired", False))
            active = enabled if meta.get("trigger") == "instant" else (enabled and fired)
            result[egg_id] = {
                **meta,
                "enabled": enabled,
                "fired": fired,
                "active": active,
                "version": version,
            }
        return result


def set_easter_egg_state(egg_id: str, enabled: bool) -> dict[str, Any]:
    if egg_id not in EASTER_EGGS:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy easter egg '{egg_id}'.")
    meta = EASTER_EGGS[egg_id]
    with STATE_LOCK:
        cfg = _load_config_unlocked()
        saved = cfg.get("easter_eggs")
        if not isinstance(saved, dict):
            saved = {}
        entry = saved.get(egg_id) if isinstance(saved.get(egg_id), dict) else {}
        prev = bool(entry.get("enabled", False))
        version = int(entry.get("version", 0))
        is_instant = meta.get("trigger") == "instant"
        if enabled and not prev and is_instant:
            version += 1
        fired = False
        saved[egg_id] = {"enabled": bool(enabled), "version": version, "fired": fired}
        cfg["easter_eggs"] = saved
        if egg_id == "muahehehe":
            cfg["easter_egg_enabled"] = bool(enabled)
            cfg["easter_egg_version"] = version
        _save_config_unlocked(cfg)
        active = bool(enabled) if is_instant else False
        return {
            **meta,
            "enabled": bool(enabled),
            "fired": fired,
            "active": active,
            "version": version,
        }


def reset_on_last_upload_fired_unlocked() -> None:
    """Re-arm on_last_upload eggs whenever new boxes are added."""
    cfg = _load_config_unlocked()
    saved = cfg.get("easter_eggs")
    if not isinstance(saved, dict):
        return
    changed = False
    for egg_id, meta in EASTER_EGGS.items():
        if meta.get("trigger") == "on_last_upload" and isinstance(saved.get(egg_id), dict):
            if saved[egg_id].get("fired"):
                saved[egg_id]["fired"] = False
                changed = True
    if changed:
        cfg["easter_eggs"] = saved
        _save_config_unlocked(cfg)


def trigger_on_last_upload_eggs_unlocked() -> list[dict[str, Any]]:
    """Bump version and mark fired for enabled on_last_upload eggs."""
    cfg = _load_config_unlocked()
    saved = cfg.get("easter_eggs")
    if not isinstance(saved, dict):
        saved = {}
    triggered: list[dict[str, Any]] = []
    changed = False

    for egg_id, meta in EASTER_EGGS.items():
        if meta.get("trigger") != "on_last_upload":
            continue
        entry = saved.get(egg_id) if isinstance(saved.get(egg_id), dict) else {}
        if egg_id == "muahehehe" and not entry and "easter_egg_enabled" in cfg:
            enabled = bool(cfg.get("easter_egg_enabled", False))
            version = int(cfg.get("easter_egg_version", 0))
        else:
            enabled = bool(entry.get("enabled", False))
            version = int(entry.get("version", 0))
        if not enabled:
            continue
        version += 1
        saved[egg_id] = {"enabled": True, "version": version, "fired": True}
        if egg_id == "muahehehe":
            cfg["easter_egg_enabled"] = True
            cfg["easter_egg_version"] = version
        changed = True
        triggered.append({**meta, "enabled": True, "fired": True, "active": True, "version": version})

    if changed:
        cfg["easter_eggs"] = saved
        _save_config_unlocked(cfg)
    return triggered


ADMIN_KEY = load_or_create_admin_key()


def is_local_request(request: Request) -> bool:
    # Requests proxied by ngrok include X-Forwarded-For / X-Forwarded-Host
    if request.headers.get("x-forwarded-for") or request.headers.get("x-forwarded-host"):
        return False
    client_host = request.client.host if request.client else ""
    return client_host in {"127.0.0.1", "::1", "localhost"}


def check_admin(request: Request) -> bool:
    if is_local_request(request):
        return True
    key = (
        request.headers.get("x-admin-key")
        or request.query_params.get("key")
        or request.cookies.get("admin_key")
        or ""
    )
    return secrets.compare_digest(key, ADMIN_KEY)


def require_admin(request: Request) -> None:
    if not check_admin(request):
        raise HTTPException(
            status_code=403,
            detail="Chỉ chủ nhà (Admin) mới có quyền thực hiện thao tác này.",
        )


def sanitize_box_name(raw: str) -> str:
    name = raw.strip()
    name = re.sub(r"\s+", "_", name)
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "", name)
    if not name or name in {".", ".."} or name.startswith("."):
        return ""
    if len(name) > 80:
        name = name[:80]
    return name


def _load_boxes_unlocked() -> list[dict[str, Any]]:
    if not BOXES_FILE.exists():
        return []
    try:
        data = json.loads(BOXES_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
    except Exception:
        pass
    return []


def _save_boxes_unlocked(boxes: list[dict[str, Any]]) -> None:
    tmp = DATA_DIR / f".boxes_{uuid.uuid4().hex}.tmp"
    tmp.write_text(json.dumps(boxes, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, BOXES_FILE)


def _sync_box_file_status(boxes: list[dict[str, Any]]) -> bool:
    """Verify files in uploads/ match metadata; return True if metadata changed."""
    changed = False
    for box in boxes:
        fname = box.get("filename")
        if fname:
            fpath = UPLOADS_DIR / fname
            if not fpath.is_file():
                box["filename"] = None
                box["uploaded_at"] = None
                box["size"] = None
                box["updated_ts"] = None
                changed = True
    return changed


def get_boxes_payload() -> list[dict[str, Any]]:
    with STATE_LOCK:
        boxes = _load_boxes_unlocked()
        if _sync_box_file_status(boxes):
            _save_boxes_unlocked(boxes)
        result = []
        for b in boxes:
            item = dict(b)
            if item.get("filename"):
                ts = item.get("updated_ts") or int(time.time() * 1000)
                item["image_url"] = f"/uploads/{item['filename']}?v={ts}"
            else:
                item["image_url"] = None
            result.append(item)
        return result


def get_ngrok_public_url() -> str | None:
    try:
        with urllib.request.urlopen("http://127.0.0.1:4040/api/tunnels", timeout=0.6) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            tunnels = payload.get("tunnels", [])
            for t in tunnels:
                url = t.get("public_url", "")
                if url.startswith("https://"):
                    return url
            for t in tunnels:
                url = t.get("public_url", "")
                if url:
                    return url
    except Exception:
        return None
    return None


def resolve_extension(filename: str | None, content_type: str | None) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext == ".jpeg":
        return ".jpg"
    if ext in ALLOWED_EXTS:
        return ext
    if content_type:
        ct = content_type.split(";")[0].strip().lower()
        if ct in CONTENT_TYPE_TO_EXT:
            return CONTENT_TYPE_TO_EXT[ct]
        guessed = mimetypes.guess_extension(ct)
        if guessed == ".jpeg":
            return ".jpg"
        if guessed in ALLOWED_EXTS:
            return guessed
    return ".jpg"


def remove_existing_box_files(box_name: str, recorded_filename: str | None = None) -> None:
    candidates: set[Path] = set()
    if recorded_filename:
        candidates.add(UPLOADS_DIR / recorded_filename)
    for ext in ALLOWED_EXTS:
        candidates.add(UPLOADS_DIR / f"{box_name}{ext}")
        candidates.add(UPLOADS_DIR / f"{box_name}{ext.upper()}")
    for p in candidates:
        try:
            if p.is_file() and p.resolve().parent == UPLOADS_DIR.resolve():
                p.unlink()
        except OSError:
            pass


class BatchRangeRequest(BaseModel):
    prefix: str = Field(default="A", max_length=30)
    start: int = Field(default=1, ge=0, le=99999)
    end: int = Field(default=10, ge=0, le=99999)
    zero_pad: bool = Field(default=False)
    suffix: str = Field(default="", max_length=30)


class BatchListRequest(BaseModel):
    names: list[str] = Field(default_factory=list)


class NoteUpdateRequest(BaseModel):
    note: str = Field(default="", max_length=200)


class DownloadSelectedRequest(BaseModel):
    boxes: list[str] = Field(default_factory=list)


class EasterEggRequest(BaseModel):
    id: str = Field(default="muahehehe", max_length=40)
    enabled: bool


app = FastAPI(title="Box Photo Collector")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
def uploader_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request) -> HTMLResponse:
    if not check_admin(request):
        return HTMLResponse(
            content=(
                "<!doctype html><html lang='vi'><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<title>Admin - Yêu cầu khóa</title>"
                "<style>body{font-family:system-ui,sans-serif;max-width:420px;margin:80px auto;padding:20px;text-align:center;color:#1e293b}"
                "input{width:100%;padding:12px;border:1px solid #cbd5e1;border-radius:10px;font-size:16px;margin:12px 0;box-sizing:border-box}"
                "button{width:100%;padding:12px;background:#2563eb;color:#fff;border:0;border-radius:10px;font-size:16px;font-weight:600;cursor:pointer}</style>"
                "</head><body><h2>Trang quản trị (Chủ nhà)</h2>"
                "<p>Nhập mã Admin để tiếp tục hoặc mở trực tiếp trên máy chủ tại <code>localhost</code>.</p>"
                "<form method='get' action='/admin'><input name='key' placeholder='Nhập mã Admin...' required autofocus>"
                "<button type='submit'>Mở trang Admin</button></form></body></html>"
            ),
            status_code=403,
        )

    html = (STATIC_DIR / "admin.html").read_text(encoding="utf-8")
    response = HTMLResponse(content=html)
    key_param = request.query_params.get("key")
    if key_param and secrets.compare_digest(key_param, ADMIN_KEY):
        response.set_cookie("admin_key", ADMIN_KEY, httponly=True, samesite="lax")
    return response


@app.get("/api/boxes")
def list_boxes() -> dict[str, Any]:
    boxes = get_boxes_payload()
    uploaded = sum(1 for b in boxes if b.get("filename"))
    eggs = get_easter_eggs_state()
    return {
        "boxes": boxes,
        "total": len(boxes),
        "uploaded": uploaded,
        "pending": len(boxes) - uploaded,
        "easter_egg": eggs["muahehehe"],
        "easter_eggs": eggs,
    }


@app.post("/api/easter-egg", dependencies=[Depends(require_admin)])
def toggle_easter_egg(payload: EasterEggRequest) -> dict[str, Any]:
    updated = set_easter_egg_state(payload.id, payload.enabled)
    return {"ok": True, "easter_egg": updated, "easter_eggs": get_easter_eggs_state()}


@app.get("/api/status", dependencies=[Depends(require_admin)])
def admin_status(request: Request) -> dict[str, Any]:
    ngrok_url = get_ngrok_public_url()
    base_url = ngrok_url or str(request.base_url).rstrip("/")
    eggs = get_easter_eggs_state()
    return {
        "uploads_dir": str(UPLOADS_DIR),
        "ngrok_url": ngrok_url,
        "share_url": f"{base_url}/",
        "admin_share_url": f"{base_url}/admin?key={ADMIN_KEY}",
        "admin_key": ADMIN_KEY,
        "is_local": is_local_request(request),
        "easter_egg": eggs["muahehehe"],
        "easter_eggs": eggs,
    }


@app.post("/api/boxes/batch-range", dependencies=[Depends(require_admin)])
def create_boxes_range(payload: BatchRangeRequest) -> dict[str, Any]:
    if payload.end < payload.start:
        raise HTTPException(status_code=400, detail="Số kết thúc phải lớn hơn hoặc bằng số bắt đầu.")
    count = payload.end - payload.start + 1
    if count > 500:
        raise HTTPException(status_code=400, detail="Tối đa tạo 500 box mỗi lần.")

    width = len(str(payload.end)) if payload.zero_pad else 0
    raw_names = []
    for i in range(payload.start, payload.end + 1):
        num = str(i).zfill(width) if width else str(i)
        raw_names.append(f"{payload.prefix}{num}{payload.suffix}")

    return _add_boxes(raw_names)


@app.post("/api/boxes/batch-list", dependencies=[Depends(require_admin)])
def create_boxes_list(payload: BatchListRequest) -> dict[str, Any]:
    if len(payload.names) > 500:
        raise HTTPException(status_code=400, detail="Tối đa tạo 500 box mỗi lần.")
    return _add_boxes(payload.names)


def _add_boxes(raw_names: list[str]) -> dict[str, Any]:
    created: list[str] = []
    skipped: list[str] = []
    now = datetime.now().isoformat(timespec="seconds")

    with STATE_LOCK:
        boxes = _load_boxes_unlocked()
        existing_lower = {b["name"].lower() for b in boxes}

        for raw in raw_names:
            name = sanitize_box_name(raw)
            if not name:
                continue
            if name.lower() in existing_lower:
                skipped.append(name)
                continue
            existing_lower.add(name.lower())
            boxes.append(
                {
                    "name": name,
                    "note": "",
                    "filename": None,
                    "size": None,
                    "uploaded_at": None,
                    "updated_ts": None,
                    "created_at": now,
                }
            )
            created.append(name)

        _save_boxes_unlocked(boxes)
        if created:
            reset_on_last_upload_fired_unlocked()

    return {"created": created, "skipped": skipped, "total_created": len(created)}


@app.patch("/api/boxes/{box_name}/note", dependencies=[Depends(require_admin)])
def update_box_note(box_name: str, payload: NoteUpdateRequest) -> dict[str, Any]:
    clean = sanitize_box_name(box_name)
    with STATE_LOCK:
        boxes = _load_boxes_unlocked()
        for b in boxes:
            if b["name"] == clean:
                b["note"] = payload.note.strip()
                _save_boxes_unlocked(boxes)
                return {"ok": True, "box": b}
    raise HTTPException(status_code=404, detail="Không tìm thấy box.")


@app.post("/api/boxes/{box_name}/upload")
async def upload_box_photo(box_name: str, file: UploadFile = File(...)) -> dict[str, Any]:
    clean = sanitize_box_name(box_name)
    if not clean:
        raise HTTPException(status_code=400, detail="Tên box không hợp lệ.")

    # Verify box exists before reading full body
    with STATE_LOCK:
        boxes = _load_boxes_unlocked()
        target_exists = any(b["name"] == clean for b in boxes)
    if not target_exists:
        raise HTTPException(status_code=404, detail=f"Box '{clean}' không tồn tại trong danh sách.")

    if file.content_type and not file.content_type.startswith("image/") and file.content_type != "application/octet-stream":
        raise HTTPException(status_code=400, detail="Vui lòng chỉ tải lên file ảnh.")

    ext = resolve_extension(file.filename, file.content_type)
    target_filename = f"{clean}{ext}"
    tmp_path = UPLOADS_DIR / f".tmp_{uuid.uuid4().hex}{ext}"

    total_bytes = 0
    try:
        with tmp_path.open("wb") as out:
            while True:
                chunk = await file.read(1024 * 256)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="Ảnh quá lớn (tối đa 30MB).")
                out.write(chunk)
        if total_bytes == 0:
            raise HTTPException(status_code=400, detail="File ảnh trống.")
    except HTTPException:
        tmp_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        tmp_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Lỗi khi lưu ảnh: {exc}") from exc
    finally:
        await file.close()

    now_iso = datetime.now().isoformat(timespec="seconds")
    now_ts = int(time.time() * 1000)

    triggered_eggs: list[dict[str, Any]] = []
    with STATE_LOCK:
        boxes = _load_boxes_unlocked()
        _sync_box_file_status(boxes)
        target = next((b for b in boxes if b["name"] == clean), None)
        if not target:
            tmp_path.unlink(missing_ok=True)
            raise HTTPException(status_code=404, detail="Box đã bị xóa khỏi danh sách.")

        was_all_done = len(boxes) > 0 and all(bool(b.get("filename")) for b in boxes)

        remove_existing_box_files(clean, target.get("filename"))
        final_path = UPLOADS_DIR / target_filename
        os.replace(tmp_path, final_path)

        target["filename"] = target_filename
        target["size"] = total_bytes
        target["uploaded_at"] = now_iso
        target["updated_ts"] = now_ts
        _save_boxes_unlocked(boxes)

        is_all_done = len(boxes) > 0 and all(bool(b.get("filename")) for b in boxes)
        if is_all_done and not was_all_done:
            triggered_eggs = trigger_on_last_upload_eggs_unlocked()

    return {
        "ok": True,
        "name": clean,
        "filename": target_filename,
        "size": total_bytes,
        "uploaded_at": now_iso,
        "image_url": f"/uploads/{target_filename}?v={now_ts}",
        "triggered_easter_eggs": triggered_eggs,
    }


@app.delete("/api/boxes/{box_name}/photo", dependencies=[Depends(require_admin)])
def delete_box_photo(box_name: str) -> dict[str, Any]:
    clean = sanitize_box_name(box_name)
    with STATE_LOCK:
        boxes = _load_boxes_unlocked()
        target = next((b for b in boxes if b["name"] == clean), None)
        if not target:
            raise HTTPException(status_code=404, detail="Không tìm thấy box.")
        remove_existing_box_files(clean, target.get("filename"))
        target["filename"] = None
        target["size"] = None
        target["uploaded_at"] = None
        target["updated_ts"] = None
        _save_boxes_unlocked(boxes)
    return {"ok": True}


@app.delete("/api/boxes/{box_name}", dependencies=[Depends(require_admin)])
def delete_box(box_name: str) -> dict[str, Any]:
    clean = sanitize_box_name(box_name)
    with STATE_LOCK:
        boxes = _load_boxes_unlocked()
        target = next((b for b in boxes if b["name"] == clean), None)
        if not target:
            raise HTTPException(status_code=404, detail="Không tìm thấy box.")
        remove_existing_box_files(clean, target.get("filename"))
        boxes = [b for b in boxes if b["name"] != clean]
        _save_boxes_unlocked(boxes)
    return {"ok": True}


@app.delete("/api/boxes", dependencies=[Depends(require_admin)])
def clear_all_boxes() -> dict[str, Any]:
    with STATE_LOCK:
        boxes = _load_boxes_unlocked()
        for b in boxes:
            remove_existing_box_files(b["name"], b.get("filename"))
        _save_boxes_unlocked([])
    return {"ok": True}


@app.get("/uploads/{filename}")
def serve_uploaded_file(filename: str, download: bool = Query(default=False)) -> FileResponse:
    if "/" in filename or "\\" in filename or filename.startswith("."):
        raise HTTPException(status_code=400, detail="Tên file không hợp lệ.")
    fpath = (UPLOADS_DIR / filename).resolve()
    if fpath.parent != UPLOADS_DIR.resolve() or not fpath.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy ảnh.")
    headers = {"Cache-Control": "no-store"}
    if download:
        return FileResponse(fpath, filename=fpath.name, headers=headers)
    return FileResponse(fpath, headers=headers)


def _build_zip_response(selected_names: list[str] | None = None) -> StreamingResponse:
    boxes = get_boxes_payload()
    if selected_names is not None:
        wanted = {sanitize_box_name(n) for n in selected_names if sanitize_box_name(n)}
        boxes = [b for b in boxes if b["name"] in wanted]

    files = [
        UPLOADS_DIR / b["filename"]
        for b in boxes
        if b.get("filename") and (UPLOADS_DIR / b["filename"]).is_file()
    ]
    if not files:
        raise HTTPException(status_code=404, detail="Chưa có ảnh nào để tải về.")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_STORED) as zf:
        for fpath in files:
            zf.write(fpath, arcname=fpath.name)
    buf.seek(0)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    prefix = "box_photos_selected" if selected_names is not None else "box_photos"
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{prefix}_{stamp}.zip"'},
    )


@app.get("/api/download-zip", dependencies=[Depends(require_admin)])
def download_all_zip(boxes: str | None = Query(default=None)) -> StreamingResponse:
    selected = [s.strip() for s in boxes.split(",") if s.strip()] if boxes else None
    return _build_zip_response(selected)


@app.post("/api/download-zip", dependencies=[Depends(require_admin)])
def download_selected_zip(payload: DownloadSelectedRequest) -> StreamingResponse:
    if not payload.boxes:
        raise HTTPException(status_code=400, detail="Vui lòng chọn ít nhất 1 box có ảnh.")
    return _build_zip_response(payload.boxes)


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port)
