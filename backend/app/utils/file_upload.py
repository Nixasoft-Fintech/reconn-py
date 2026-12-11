import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile

from app.utils.file_reader import SUPPORTED_EXTENSIONS

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024


def safe_filename(filename: str | None) -> str:
    name = (filename or "uploaded_file").replace("\\", "/").split("/")[-1].strip()
    return name or "uploaded_file"


async def save_upload(upload: UploadFile, folder: Path) -> Path:
    original_name = safe_filename(upload.filename)
    suffix = Path(original_name).suffix.lower()

    if suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file type for '{original_name}'. Use CSV, XLSX or XLS.",
        )

    target = folder / f"{uuid.uuid4().hex}{suffix}"
    total = 0

    try:
        with target.open("wb") as output:
            while chunk := await upload.read(CHUNK_SIZE):
                total += len(chunk)

                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"'{original_name}' exceeds the 50 MB upload limit.",
                    )

                output.write(chunk)
    finally:
        await upload.close()

    if total == 0:
        target.unlink(missing_ok=True)
        raise HTTPException(
            status_code=400,
            detail=f"'{original_name}' is empty.",
        )

    return target
