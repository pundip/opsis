"""Capabilities an admin gives to, or takes from, people and groups (ADR-030).

One rule for every capability: a setting on the person wins; otherwise a "no" on
any of their groups wins over a "yes"; otherwise the capability's default, which goes by
role. "May use the workspace key" (v2 V1) is off for everyone by default. "May export"
(V7) is on for editors and admins, and off for viewers.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Mapping

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from opsis.auth.principal import Principal, Role
from opsis.db.models import CapabilityGrant, Group, GroupMember, User
from opsis.errors import ApiError
from opsis.services import audit

WORKSPACE_KEY = "assistant.workspace_key"
EXPORT = "dashboards:export"
# The roles that have a capability when nothing is said of the person or their groups.
DEFAULTS: dict[str, frozenset[Role]] = {
    WORKSPACE_KEY: frozenset(),
    EXPORT: frozenset({Role.EDITOR, Role.ADMIN}),
}


def group_ids(db: Session, user_id: uuid.UUID) -> list[str]:
    """The person's groups as they are now (not as their session began)."""
    rows = db.scalars(select(GroupMember.group_id).where(GroupMember.user_id == user_id)).all()
    return [str(group) for group in rows]


def allowed(
    db: Session, capability: str, user_id: uuid.UUID, groups: Iterable[str] | None = None
) -> bool:
    groups = list(groups) if groups is not None else group_ids(db, user_id)
    names = [f"user:{user_id}", *(f"group:{group}" for group in groups)]
    rows = dict(
        db.execute(
            select(CapabilityGrant.grantee, CapabilityGrant.allowed).where(
                CapabilityGrant.capability == capability, CapabilityGrant.grantee.in_(names)
            )
        ).all()
    )
    role = db.scalar(select(User.role).where(User.id == user_id))
    return decided(capability, rows, str(user_id), role or "", groups)


def decided(
    capability: str, rows: Mapping[str, bool], user_id: str, role: str, groups: Collection[str]
) -> bool:
    """Whether a person has a capability, given what is set (`rows`, by grantee)."""
    own = rows.get(f"user:{user_id}")
    if own is not None:
        return bool(own)
    by_group = [rows[f"group:{group}"] for group in groups if f"group:{group}" in rows]
    if by_group:
        return all(by_group)
    return role in DEFAULTS[capability]


def grantee_named(db: Session, text: str) -> str:
    """ "user:<id>" or "group:<id>" as it is stored, or 404 when there is none."""
    kind, _, raw = text.partition(":")
    try:
        target = uuid.UUID(raw)
    except ValueError:
        target = None
    found = None
    if target is not None and kind in ("user", "group"):
        found = db.get(User, target) if kind == "user" else db.get(Group, target)
    if found is None:
        raise ApiError(
            404,
            "not_found",
            "Name a person (user:<id>) or a group (group:<id>) that exists.",
            [{"path": "/grantee", "message": "No such person or group."}],
        )
    return f"{kind}:{target}"


def overview(
    db: Session, capability: str
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Every person and every group, with what is set for each (`grant`) and, for a
    person, what that comes to (`may`)."""
    given = rows(db, capability)
    memberships: dict[str, list[str]] = {}
    for user_id, group_id in db.execute(select(GroupMember.user_id, GroupMember.group_id)).all():
        memberships.setdefault(str(user_id), []).append(str(group_id))
    people: list[dict[str, object]] = [
        {
            "id": str(user.id),
            "displayName": user.display_name,
            "email": user.email,
            "role": user.role,
            "isActive": user.is_active,
            "grant": given.get(f"user:{user.id}"),
            "may": decided(
                capability, given, str(user.id), user.role, memberships.get(str(user.id), [])
            ),
        }
        for user in db.scalars(
            select(User).where(User.is_builtin.is_(False)).order_by(User.display_name, User.email)
        )
    ]
    groups: list[dict[str, object]] = [
        {"id": str(group.id), "name": group.name, "grant": given.get(f"group:{group.id}")}
        for group in db.scalars(select(Group).order_by(Group.name))
    ]
    return people, groups


def rows(db: Session, capability: str) -> dict[str, bool]:
    """Every setting of a capability, by grantee."""
    return dict(
        db.execute(
            select(CapabilityGrant.grantee, CapabilityGrant.allowed).where(
                CapabilityGrant.capability == capability
            )
        ).all()
    )


def set_grant(
    db: Session, actor: Principal, capability: str, grantee: str, value: bool | None
) -> None:
    """Allow (True), withhold (False) or go back to the default (None). Audited; commits."""
    if capability not in DEFAULTS:
        raise KeyError(capability)
    row = db.scalar(
        select(CapabilityGrant).where(
            CapabilityGrant.capability == capability, CapabilityGrant.grantee == grantee
        )
    )
    before = row.allowed if row is not None else None
    if value is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(
            CapabilityGrant(
                capability=capability, grantee=grantee, allowed=value, created_by=actor.user_id
            )
        )
    else:
        row.allowed = value
    audit.record(
        db,
        action="grant.changed",
        actor=actor,
        target_type="capability",
        target_id=capability,
        detail={"capability": capability, "grantee": grantee, "from": before, "to": value},
    )
    db.commit()


def forget(db: Session, grantee: str) -> None:
    """Remove a deleted group's (or person's) settings. Does not commit."""
    db.execute(delete(CapabilityGrant).where(CapabilityGrant.grantee == grantee))
