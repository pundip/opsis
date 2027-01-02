"""Who may take a dashboard out of Opsis as a file, and how large one may be (ADR-044)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from opsis.auth.principal import Principal
from opsis.services import grants, workspace_settings
from opsis.settings import Settings

MAX_CAP_MB = 200


def may_export(db: Session, principal: Principal) -> bool:
    """Whether this person may, themselves: not their access token, and not someone they
    look at the data as."""
    return principal.auth_method in ("none", "session") and grants.allowed(
        db, grants.EXPORT, principal.user_id
    )


def interactive_on(db: Session) -> bool:
    return bool(workspace_settings.get(db, workspace_settings.EXPORT_INTERACTIVE))


def cap_mb(db: Session, settings: Settings) -> int:
    chosen = workspace_settings.get(db, workspace_settings.EXPORT_MAX_MB)
    return int(chosen or settings.export_max_mb)


def offered(db: Session, settings: Settings, principal: Principal) -> dict[str, bool]:
    """What this person is offered: an interactive file, and a PDF or a picture."""
    allowed = may_export(db, principal)
    return {
        "interactive": allowed and interactive_on(db),
        "static": allowed and settings.feature_static_export,
    }
