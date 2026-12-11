"""Who am I: the signed-in user (or API token owner) and their workspaces."""
from fastapi import APIRouter, Request
from sqlalchemy.orm import Session

from app import auth
from app.api.deps import SessionDep, UserDep
from app.models import User
from app.schemas import MeOut

router = APIRouter(tags=["account"])


@router.get("/me", response_model=MeOut)
def me(request: Request, user: User = UserDep, db: Session = SessionDep):
    return MeOut(id=user.id, email=user.email, name=user.name, token_scope=request.state.token_scope,
                 workspaces=[{"id": ws.id, "slug": ws.slug, "name": ws.name, "role": role}
                             for ws, role in auth.workspaces_for(db, user)])
