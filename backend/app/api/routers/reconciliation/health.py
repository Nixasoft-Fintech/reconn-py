from fastapi import APIRouter, Request

router = APIRouter()


@router.get("/api/health")
async def health(request: Request) -> dict[str, str]:
    return {"status": "ok", "service": request.app.title}
