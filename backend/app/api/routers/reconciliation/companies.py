from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user, require_admin
from app.db_models.user import User
from app.schemas.company import CompanyCreate, CompanyUpdate
from app.services.company_service import (
    create_company,
    delete_company,
    get_company,
    list_companies,
    serialize_company,
    update_company,
)
from app.services.errors import ServiceError
from app.services.reconciliation.query import get_db_session
from app.utils.pagination import DEFAULT_LIMIT, DEFAULT_PAGE, PageParam

router = APIRouter()


def _raise_service_error(exc: ServiceError) -> None:
    """Translate an expected service failure into an HTTP response."""
    raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.post("/api/companies", status_code=201)
def create_company_endpoint(
    payload: CompanyCreate,
    session: Session = Depends(get_db_session),
    current_user: User = Depends(require_admin),
) -> dict[str, Any]:
    """Create a reusable company record. Admin only."""
    try:
        company = create_company(
            session,
            name=payload.name,
            alias=payload.alias,
        )
    except ServiceError as exc:
        _raise_service_error(exc)

    return serialize_company(company)


@router.get("/api/companies")
def list_companies_endpoint(
    search: str | None = Query(None, max_length=255),
    page: PageParam = DEFAULT_PAGE,
    limit: int = Query(DEFAULT_LIMIT, ge=1),
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return companies sorted alphabetically by name. Admin only."""
    total, items = list_companies(
        session,
        page=page,
        limit=limit,
        search=search,
    )

    total_pages = (total + limit - 1) // limit

    return {
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
        "has_next": page < total_pages,
        "has_previous": page > 1,
        "items": [serialize_company(company) for company in items],
    }


@router.get("/api/companies/{company_id}")
def get_company_endpoint(
    company_id: uuid.UUID,
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return one company by id. Authenticated users only."""
    try:
        company = get_company(session, company_id)
    except ServiceError as exc:
        _raise_service_error(exc)

    return serialize_company(company)


@router.put("/api/companies/{company_id}")
def update_company_endpoint(
    company_id: uuid.UUID,
    payload: CompanyUpdate,
    session: Session = Depends(get_db_session),
    current_user: User = Depends(require_admin),
) -> dict[str, Any]:
    """Edit the name and/or alias of one company. Admin only."""
    try:
        company = update_company(
            session,
            company_id,
            name=payload.name,
            alias=payload.alias,
            alias_supplied="alias" in payload.model_fields_set,
        )
    except ServiceError as exc:
        _raise_service_error(exc)

    return serialize_company(company)


@router.delete("/api/companies/{company_id}")
def delete_company_endpoint(
    company_id: uuid.UUID,
    session: Session = Depends(get_db_session),
    current_user: User = Depends(require_admin),
) -> dict[str, Any]:
    """Delete one company that has no reconciliation references. Admin only."""
    try:
        delete_company(session, company_id)
    except ServiceError as exc:
        _raise_service_error(exc)

    return {"company_id": str(company_id), "deleted": True}
