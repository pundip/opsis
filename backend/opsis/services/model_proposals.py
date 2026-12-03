"""Model changes the assistant proposes (agreed at the V2 review, ADR-039).

The assistant does not change the workspace model. It proposes a change (JSON Patch
on the version it read): Opsis checks it as a save would, keeps it, and the person
sees what it changes, with Apply and Discard. Nothing changes until they apply it;
the change is then saved as a model version authored by the assistant, with its
summary as the version's note. A proposal belongs to the person the assistant
worked for, and only they see it or act on it.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from opsis.auth.principal import Principal
from opsis.db.models import ModelProposal
from opsis.errors import ApiError
from opsis.semantic import workspace as ws
from opsis.services import audit
from opsis.services import workspace_model as wm
from opsis.settings import Settings

MAX_PENDING = 50  # per person: the oldest pending ones go first
MESSAGE = "Proposed by the assistant: "


def _names(ops: Sequence[Mapping[str, Any]], key: str) -> list[str]:
    found = set()
    for op in ops:
        parts = str(op.get("path", "")).split("/")
        if len(parts) > 2 and parts[1] == key:
            found.add(parts[2].replace("~1", "/").replace("~0", "~"))
    return sorted(found)


def _changes(ops: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "tables": _names(ops, "tables"),
        "relationships": _names(ops, "relationships"),
        "ops": list(ops),
    }


def _own(
    db: Session, principal: Principal, proposal_id: uuid.UUID, *, lock: bool = False
) -> ModelProposal:
    query = select(ModelProposal).where(
        ModelProposal.id == proposal_id, ModelProposal.user_id == principal.user_id
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ApiError(404, "not_found", "There is no such proposal.")
    return row


def propose(
    db: Session,
    settings: Settings,
    principal: Principal,
    *,
    ops: Sequence[Mapping[str, Any]],
    summary: str,
    base_version: int | None = None,
    conversation_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Check a change as a save would, and keep it for the person to apply. Refused
    (422) when it would add problems or changes nothing they can see."""
    if principal.user_id is None:
        raise ApiError(403, "forbidden", "Only a signed-in person can be shown a proposal.")
    state = wm.current(db)
    base = state.version if base_version is None else base_version
    checked, _ = wm.validate(db, settings, principal, ops=ops, base_version=base)
    if not checked["valid"]:
        raise ApiError(
            422,
            "invalid_model",
            "The change would add problems to the model, so it was not proposed.",
            checked["problems"],
        )
    before = ws.visible_part(state.effective, wm.visible_to(db, principal))
    if not ws.diff_ops(before, checked["document"]):
        raise ApiError(
            422, "no_change", "The model is already like that: there is nothing to propose."
        )
    row = ModelProposal(
        user_id=principal.user_id,
        conversation_id=conversation_id,
        base_version=base,
        ops=[dict(op) for op in ops],
        summary=" ".join(summary.split())[:500] or "A change to the model",
    )
    db.add(row)
    pending = db.scalars(
        select(ModelProposal)
        .where(ModelProposal.user_id == principal.user_id, ModelProposal.status == "pending")
        .order_by(ModelProposal.created_at.desc())
        .offset(MAX_PENDING)
    ).all()
    for old in pending:
        old.status = "discarded"
        old.decided_at = datetime.now(UTC)
    db.commit()
    return describe(db, settings, principal, row.id)


def describe(
    db: Session, settings: Settings, principal: Principal, proposal_id: uuid.UUID
) -> dict[str, Any]:
    """A proposal and what it changes: for a pending one, checked again against the
    model as it is now (it may no longer apply); for an applied one, what was saved."""
    row = _own(db, principal, proposal_id)
    state = wm.current(db)
    entry: dict[str, Any] = {
        "id": str(row.id),
        "status": row.status,
        "summary": row.summary,
        "baseVersion": row.base_version,
        "modelVersion": state.version,
        "appliedVersion": row.applied_version,
        "createdAt": row.created_at.isoformat() if row.created_at else None,
        "decidedAt": row.decided_at.isoformat() if row.decided_at else None,
        "problems": [],
        "warnings": [],
        "canApply": False,
    }
    if row.status == "applied" and row.applied_version:
        entry["changes"] = wm.diff(db, principal, row.applied_version - 1, row.applied_version)
        return entry
    allowed = wm.visible_to(db, principal)
    before = ws.visible_part(state.effective, allowed)
    try:
        checked, _ = wm.validate(
            db, settings, principal, ops=row.ops, base_version=row.base_version
        )
    except ApiError as exc:
        entry["changes"] = _changes(row.ops)
        entry["problems"] = [{"path": "", "message": exc.message}]
        return entry
    entry["changes"] = _changes(ws.diff_ops(before, checked.get("document") or before))
    entry["problems"] = checked["problems"]
    entry["warnings"] = checked["warnings"]
    entry["canApply"] = row.status == "pending" and checked["valid"]
    return entry


def apply(
    db: Session, settings: Settings, principal: Principal, proposal_id: uuid.UUID
) -> dict[str, Any]:
    """Save the proposed change as a model version authored by the assistant."""
    row = _own(db, principal, proposal_id, lock=True)
    if row.status != "pending":
        raise ApiError(409, "not_pending", f"This proposal was already {row.status}.")
    before = wm.current(db).version
    # Marked applied in the transaction that saves the model (wm.save commits it), so
    # two clicks cannot both apply it; a refused save rolls the mark back.
    row.status = "applied"
    row.decided_at = datetime.now(UTC)
    ops, base, summary = list(row.ops), row.base_version, row.summary
    state = wm.save(
        db,
        settings,
        principal,
        ops=ops,
        base_version=base,
        message=(MESSAGE + summary)[:500],
        author_type="agent",
    )
    row = _own(db, principal, proposal_id)
    saved = state.version != before
    row.applied_version = state.version if saved else None
    audit.record(
        db,
        action="model.proposal_applied",
        actor=principal,
        target_type="workspace_model",
        target_id="workspace",
        detail={"proposal": str(row.id), "version": state.version, "saved": saved},
    )
    db.commit()
    return describe(db, settings, principal, proposal_id)


def discard(
    db: Session, settings: Settings, principal: Principal, proposal_id: uuid.UUID
) -> dict[str, Any]:
    row = _own(db, principal, proposal_id, lock=True)
    if row.status != "pending":
        raise ApiError(409, "not_pending", f"This proposal was already {row.status}.")
    row.status = "discarded"
    row.decided_at = datetime.now(UTC)
    db.commit()
    return describe(db, settings, principal, proposal_id)
