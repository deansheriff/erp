"""People for the phone app (Phase 14e, ADR 0036): the colleague directory, with the same
fields and scope as on the web (name, position, department, branch, work email)."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.authz.declarations import requires
from app.core.db import get_db
from app.core.errors import NotFound
from app.identity.schemas import Actor
from app.modules.hr import directory
from app.modules.hr.schemas import DirectoryEntry
from app.web.access import require_actor

api = APIRouter(prefix="/api/v1/people", tags=["people"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]


def _json(e: DirectoryEntry) -> dict[str, Any]:
    return {
        "id": str(e.id),
        "name": e.full_name,
        "initials": e.initials,
        "position": e.position,
        "acting": e.position_kind == "acting",
        "department": e.department,
        "branch": e.branch,
        "work_email": e.work_email,
    }


@api.get("")
@requires("hr.employee.read")
def search(db: Db, actor: CurrentActor, q: str = "", page: int = 1) -> dict[str, Any]:
    result = directory.search(db, actor, q=q, page=max(page, 1))
    return {
        "people": [_json(e) for e in result.entries],
        "total": result.total,
        "page": result.page,
        "pages": result.pages,
    }


@api.get("/{employee_id}")
@requires("hr.employee.read")
def person(db: Db, actor: CurrentActor, employee_id: uuid.UUID) -> dict[str, Any]:
    found = directory.entry(db, actor, employee_id)
    if found is None:
        raise NotFound()
    return _json(found)
