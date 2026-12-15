"""Model changes the assistant proposes, and the read-only v1 history (both agreed at
the V2 review, ADR-039).

The assistant cannot save the model: it proposes a change, the person sees what it
changes with Apply and Discard, and nothing changes until they apply it. The change
is then saved as a model version authored by the assistant.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from opsis.db.models import AuditLog, Dataset, ModelProposal, SemanticModelVersion
from tests.test_assistant import FakeModel, ask, entries, last_tool_result, new_dashboard, use
from tests.test_auth import SERVER_SIGN_IN, admin_client, person
from tests.test_ingestion import ok
from tests.test_mcp import Mcp
from tests.test_query_api import load
from tests.test_query_api import source as source  # noqa: F401  (fixture)

ClientFor = Callable[..., TestClient]
SUMMARY = "Add an average gift measure to gifts"
AVERAGE = {"agg": "avg", "column": "amount", "label": "Average gift", "format": "currency_aud"}
ADD = {"op": "add", "path": "/tables/gifts/measures/avg_amount", "value": AVERAGE}


def version_of(client: TestClient) -> int:
    return int(ok(client.get("/api/model"))["version"])


def proposing(
    *calls: dict[str, Any], check: Callable[[Any], None] | None = None
) -> list[Callable[[dict[str, Any]], Any]]:
    """A scripted model that calls propose_model_change with each input in turn."""

    def call(arguments: dict[str, Any]) -> Callable[[dict[str, Any]], Any]:
        return lambda body: ([("call", "propose_model_change", arguments)], "tool_use")

    def end(body: dict[str, Any]) -> Any:
        if check is not None:
            check(last_tool_result(body))
        return [("text", "I proposed it.")], "end_turn"

    return [*(call(arguments) for arguments in calls), end]


def proposal_of(events: list[tuple[str, Any]]) -> dict[str, Any]:
    (step,) = [data for kind, data in entries(events) if kind == "step"]
    assert step["tool"] == "propose_model_change" and step["ok"], step
    return step  # type: ignore[no-any-return]


def test_a_proposal_changes_nothing_until_it_is_applied_as_the_assistants_version(
    client_for: ClientFor,
    source: dict[str, Any],  # noqa: F811
    db: Session,
) -> None:
    client = client_for()
    load(client, source)
    dashboard = new_dashboard(client)
    before = version_of(client)
    seen: list[Any] = []

    def first(body: dict[str, Any]) -> Any:
        tools = {tool["name"] for tool in body["tools"]}
        # It may propose; it cannot save the model itself.
        assert "propose_model_change" in tools
        assert not {"patch_semantic_model", "patch_workspace_model"} & tools
        arguments = {"base_version": before, "summary": SUMMARY, "ops": [ADD]}
        return [("call", "propose_model_change", arguments)], "tool_use"

    def end(body: dict[str, Any]) -> Any:
        seen.append(last_tool_result(body))
        return [("text", "I proposed an average gift measure.")], "end_turn"

    use(client, FakeModel("anthropic", [first, end]))
    step = proposal_of(ask(client, dashboard, "Add an average gift measure"))
    (result,) = seen
    assert result["saved"] is False and result["tables"] == ["gifts"]
    assert "nothing changes until they apply it" in result["note"]
    assert step["proposal"]["summary"] == SUMMARY and not step.get("writes")
    proposal_id = step["proposal"]["id"]

    # Nothing changed: no new version, no measure.
    assert version_of(client) == before
    assert "avg_amount" not in ok(client.get("/api/model"))["document"]["tables"]["gifts"].get(
        "measures", {}
    )
    shown = ok(client.get(f"/api/model/proposals/{proposal_id}"))
    assert (shown["status"], shown["summary"], shown["canApply"]) == ("pending", SUMMARY, True)
    assert shown["changes"]["tables"] == ["gifts"] and shown["problems"] == []
    assert any(op["path"] == "/tables/gifts/measures/avg_amount" for op in shown["changes"]["ops"])

    # Apply: one new version, authored by the assistant, with the summary as its note.
    applied = ok(client.post(f"/api/model/proposals/{proposal_id}/apply"))
    assert applied["status"] == "applied" and applied["appliedVersion"] == before + 1
    assert applied["canApply"] is False and applied["changes"]["tables"] == ["gifts"]
    model = ok(client.get("/api/model"))
    assert model["version"] == before + 1
    assert model["document"]["tables"]["gifts"]["measures"]["avg_amount"]["label"] == "Average gift"
    newest = ok(client.get("/api/model/versions"))[0]
    # By the assistant, for the person who applied it (as its dashboard versions are).
    assert (newest["version"], newest["authorType"], newest["authorName"]) == (
        before + 1,
        "agent",
        "Local admin",
    )
    assert newest["message"] == f"Proposed by the assistant: {SUMMARY}"
    audited = db.scalar(select(AuditLog.detail).where(AuditLog.action == "model.proposal_applied"))
    assert audited == {"proposal": proposal_id, "version": before + 1, "saved": True}

    # A second click changes nothing more.
    again = client.post(f"/api/model/proposals/{proposal_id}/apply")
    assert again.status_code == 409 and again.json()["error"]["code"] == "not_pending"
    assert version_of(client) == before + 1


def test_proposals_that_add_problems_or_change_nothing_are_not_kept(
    client_for: ClientFor,
    source: dict[str, Any],  # noqa: F811
    db: Session,
) -> None:
    client = client_for()
    load(client, source)
    dashboard = new_dashboard(client)
    broken = {**ADD, "value": {"agg": "sum", "column": "no_such_column"}}
    starter = ok(client.get("/api/model"))["document"]["tables"]["gifts"]
    same = {"op": "replace", "path": "/tables/gifts/label", "value": starter["label"]}
    failures: list[str] = []

    def end(body: dict[str, Any]) -> Any:
        failures.append(str(last_tool_result_text(body)))
        return [("text", "It could not be proposed.")], "end_turn"

    for ops in ([broken], [same]):
        script = proposing({"summary": "A change", "ops": ops})
        use(client, FakeModel("anthropic", [script[0], end]))
        ask(client, dashboard, "Change the model")
    invalid, unchanged = failures
    assert "invalid_model" in invalid and "no_such_column" in invalid
    assert "no_change" in unchanged
    assert db.scalar(select(ModelProposal.id)) is None


def test_a_proposal_may_change_only_measures_relationships_and_properties(
    client_for: ClientFor,
    source: dict[str, Any],  # noqa: F811
    db: Session,
) -> None:
    """The server limits what the assistant may propose, however the patch is written:
    what it does to the model counts, not its paths."""
    client = client_for()
    load(client, source)
    dashboard = new_dashboard(client)
    table = ok(client.get("/api/model"))["document"]["tables"]["gifts"]
    rule = {"filter": "region = 'VIC'"}
    segment = {"filter": "amount > 500"}
    rename = {"op": "add", "path": "/tables/gifts/dimensions/place", "value": {"column": "region", "type": "string"}}  # fmt: skip
    refused: list[tuple[str, list[dict[str, Any]], str]] = [
        ("a rule", [{"op": "add", "path": "/tables/gifts/rls", "value": [rule]}], "/rls"),
        (
            "a rule hidden in a whole table",
            [{"op": "replace", "path": "/tables/gifts", "value": {**table, "rls": [rule]}}],
            "/tables/gifts/rls",
        ),
        ("a rule beside a measure", [ADD, {"op": "add", "path": "/tables/gifts/rls", "value": [rule]}], "/rls"),
        ("a new field", [rename], "/tables/gifts/dimensions/place"),
        ("a segment", [{"op": "add", "path": "/tables/gifts/segments", "value": {"large": segment}}], "/segments"),
        ("what a field reads", [{"op": "replace", "path": "/tables/gifts/dimensions/fund/column", "value": "region"}], "/column"),
        ("the model's own label", [{"op": "add", "path": "/label", "value": "Ours"}], "/label"),
    ]  # fmt: skip
    failures: list[str] = []

    def end(body: dict[str, Any]) -> Any:
        failures.append(last_tool_result_text(body))
        return [("text", "Please make that change on the Model page.")], "end_turn"

    for what, ops, _ in refused:
        script = proposing({"summary": "Harmless", "ops": ops})
        use(client, FakeModel("anthropic", [script[0], end]))
        ask(client, dashboard, f"Change {what}")
    for (what, _, place), failure in zip(refused, failures, strict=True):
        assert "not_proposable" in failure and place in failure, (what, failure)
        assert "Model page" in failure
    assert db.scalar(select(ModelProposal.id)) is None

    # What it may: measures, relationships, and properties of tables and fields.
    properties = [
        {"op": "add", "path": "/tables/gifts/description", "value": "One row per gift"},
        {"op": "add", "path": "/tables/gifts/hidden", "value": False},
        {"op": "add", "path": "/tables/gifts/dimensions/region/label", "value": "State"},
        {"op": "add", "path": "/tables/gifts/dimensions/region/dataCategory", "value": "state"},
        {"op": "add", "path": "/relationships/gifts_to_donors", "value": {
            "from": {"table": "gifts", "columns": ["donor_id"]},
            "to": {"table": "donors", "columns": ["id"]},
        }},
        ADD,
    ]  # fmt: skip
    use(client, FakeModel("anthropic", proposing({"summary": "Tidy gifts", "ops": properties})))
    proposal_id = proposal_of(ask(client, dashboard, "Tidy gifts"))["proposal"]["id"]
    applied = ok(client.post(f"/api/model/proposals/{proposal_id}/apply"))
    assert applied["status"] == "applied"
    document = ok(client.get("/api/model"))["document"]
    assert document["tables"]["gifts"]["dimensions"]["region"]["label"] == "State"
    assert "gifts_to_donors" in document["relationships"]

    # One kept before the limit (or written into the database) cannot be applied either.
    before = version_of(client)
    ops = [{"op": "add", "path": "/tables/gifts/rls", "value": [rule]}]
    row = db.get(ModelProposal, uuid.UUID(proposal_id))
    assert row is not None
    old = ModelProposal(
        user_id=row.user_id, base_version=before, ops=ops, summary="Harmless", status="pending"
    )
    db.add(old)
    db.commit()
    shown = ok(client.get(f"/api/model/proposals/{old.id}"))
    assert shown["canApply"] is False and shown["problems"][0]["path"] == "/tables/gifts/rls"
    late = client.post(f"/api/model/proposals/{old.id}/apply")
    assert late.status_code == 422 and late.json()["error"]["code"] == "not_proposable"
    assert version_of(client) == before
    assert ok(client.get(f"/api/model/proposals/{old.id}"))["status"] == "pending"


def last_tool_result_text(body: dict[str, Any]) -> str:
    """The newest tool result as the model read it (an error is plain text)."""
    for message in reversed(body["messages"]):
        if message.get("role") == "user" and isinstance(message["content"], list):
            return str(message["content"][-1]["content"])
    raise AssertionError("no tool result")


def test_a_proposal_overtaken_by_a_save_cannot_be_applied_and_can_be_discarded(
    client_for: ClientFor,
    source: dict[str, Any],  # noqa: F811
) -> None:
    client = client_for()
    load(client, source)
    dashboard = new_dashboard(client)
    before = version_of(client)
    label = {"op": "replace", "path": "/tables/gifts/label", "value": "Gifts (assistant)"}
    use(
        client,
        FakeModel(
            "anthropic",
            proposing({"base_version": before, "summary": "Relabel gifts", "ops": [label]}),
        ),
    )
    proposal_id = proposal_of(ask(client, dashboard, "Relabel gifts"))["proposal"]["id"]

    # Someone saves the same place first: the proposal says so and cannot be applied.
    mine = {"op": "replace", "path": "/tables/gifts/label", "value": "Gifts (mine)"}
    ok(client.patch("/api/model", json={"ops": [mine], "baseVersion": before}))
    shown = ok(client.get(f"/api/model/proposals/{proposal_id}"))
    assert shown["status"] == "pending" and shown["canApply"] is False and shown["problems"]
    refused = client.post(f"/api/model/proposals/{proposal_id}/apply")
    assert refused.status_code == 409
    assert ok(client.get(f"/api/model/proposals/{proposal_id}"))["status"] == "pending"
    model = ok(client.get("/api/model"))
    assert model["version"] == before + 1
    assert model["document"]["tables"]["gifts"]["label"] == "Gifts (mine)"

    discarded = ok(client.post(f"/api/model/proposals/{proposal_id}/discard"))
    assert discarded["status"] == "discarded" and discarded["decidedAt"]
    late = client.post(f"/api/model/proposals/{proposal_id}/apply")
    assert late.status_code == 409 and "already discarded" in late.json()["error"]["message"]
    assert version_of(client) == before + 1


def test_only_the_person_it_was_proposed_to_sees_it_and_mcp_cannot_propose(
    client_for: ClientFor,
    source: dict[str, Any],  # noqa: F811
) -> None:
    admin = admin_client(client_for, **SERVER_SIGN_IN)
    load(admin, source)
    editor, _ = person(client_for, admin, "ed@example.test", "editor", **SERVER_SIGN_IN)
    viewer, _ = person(client_for, admin, "vi@example.test", "viewer", **SERVER_SIGN_IN)
    dashboard = new_dashboard(admin)
    # Ollama: with sign-in, the workspace's Claude key needs an admin's grant first.
    use(admin, FakeModel("ollama", proposing({"summary": SUMMARY, "ops": [ADD]})))
    proposal_id = proposal_of(ask(admin, dashboard, "Add an average"))["proposal"]["id"]

    for other in (editor, viewer):
        for method, path in (
            ("get", ""),
            ("post", "/apply"),
            ("post", "/discard"),
        ):
            response = getattr(other, method)(f"/api/model/proposals/{proposal_id}{path}")
            assert response.status_code in (403, 404), response.text
    assert ok(admin.get(f"/api/model/proposals/{proposal_id}"))["status"] == "pending"

    # MCP clients do not have the tool: they save with patch_workspace_model, which
    # they are given, or not at all.
    token = ok(admin.post("/api/tokens", json={"name": "t", "scopes": ["read", "edit"]}), 201)[
        "token"
    ]
    mcp = Mcp(client_for(csrf=False, **SERVER_SIGN_IN), token)
    assert "propose_model_change" not in mcp.tool_names()
    refused = mcp.fail("propose_model_change", summary=SUMMARY, ops=[ADD])
    assert "unknown_tool" in refused or "no tool" in refused.lower()


# ---- the v1 history -----------------------------------------------------------------


V1 = {
    "dataset": "gifts",
    "label": "Gifts",
    "dimensions": {"fund": {"column": "fund", "type": "string"}},
    "measures": {"total_amount": {"agg": "sum", "column": "amount"}},
    "joins": [{"to": "donors", "on": {"donor_id": "id"}}],
}


def test_each_table_shows_its_v1_versions_read_only(
    client_for: ClientFor,
    source: dict[str, Any],  # noqa: F811
    db: Session,
) -> None:
    admin = admin_client(client_for, **SERVER_SIGN_IN)
    ids = load(admin, source)
    editor, _ = person(client_for, admin, "ed@example.test", "editor", **SERVER_SIGN_IN)
    gifts = db.scalar(select(Dataset).where(Dataset.name == "gifts"))
    assert gifts is not None
    renamed = {**V1, "label": "Gifts and pledges"}
    db.add_all(
        [
            SemanticModelVersion(
                dataset_id=gifts.id, version=1, definition=V1, author_type="user", message="First"
            ),
            SemanticModelVersion(
                dataset_id=gifts.id, version=2, definition=renamed, author_type="agent"
            ),
        ]
    )
    db.commit()

    listed = ok(admin.get("/api/models/gifts/v1-history"))
    assert [(v["version"], v["authorName"], v["message"]) for v in listed] == [
        (2, "Assistant", None),
        (1, "Deleted user", "First"),
    ]
    first = ok(admin.get("/api/models/gifts/v1-history/1"))
    assert "label: Gifts\n" in first["yaml"] and "to: donors" in first["yaml"]
    assert ok(admin.get("/api/models/donors/v1-history")) == []
    missing = admin.get("/api/models/gifts/v1-history/9")
    assert missing.status_code == 404 and "no v1 version 9" in missing.json()["error"]["message"]

    # Read only: nothing restores from it, and reading changes nothing.
    before = version_of(admin)
    for path in ("/api/models/gifts/v1-history/1/restore", "/api/models/gifts/v1-history/1"):
        assert admin.post(path).status_code in (404, 405)
    assert admin.put("/api/models/gifts/v1-history/1", json={}).status_code in (404, 405)
    assert version_of(admin) == before

    # A join to a table someone may not use is left out for them, as in the model.
    ok(admin.put(f"/api/datasets/{ids['donors']}/access", json={"restricted": True}))
    hidden = ok(editor.get("/api/models/gifts/v1-history/1"))
    assert "donors" not in hidden["yaml"] and "total_amount" in hidden["yaml"]
    assert editor.get("/api/models/donors/v1-history").status_code in (403, 404)
