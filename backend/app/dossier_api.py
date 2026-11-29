from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.dossiers import detail, review, scan

router = APIRouter()
DB = Annotated[Session, Depends(get_db)]


class Review(BaseModel):
    decision: Literal["confirm", "reject"]
    note: str = Field(min_length=4, max_length=1000)
    dossier_id: UUID | None = None
    verified_media: list[UUID] = Field(default_factory=list, max_length=2)

    @field_validator("note", mode="before")
    @classmethod
    def clean_note(cls, string):
        return string.strip() if isinstance(string, str) else string


@router.get("/dossiers/{dossier_id}")
def dossier_detail(dossier_id: UUID, db: DB):
    return detail(db, dossier_id)


@router.post("/dossiers/scan")
def scan_dossiers(db: DB):
    return scan(db)


@router.post("/dossiers/candidates/{candidate_id}/review")
def review_news(candidate_id: UUID, body: Review, db: DB):
    return review(db, candidate_id, body.decision, body.note, body.dossier_id, body.verified_media)
