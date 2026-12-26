"""授权查询的原文只存在本次响应。可分别演练对话、附件、客服副本的清理。"""
from copy import deepcopy
import json

import pytest

from care import privacy

CTX = dict(roles=["care_admin"], actor="audit", username="audit", shop="US-01",
           time="2026-12-26T10:00:00+00:00", demo=True)
RAW = "PRIVATE-SYNTHETIC-001"
FILE = "ATTACHMENT-SYNTHETIC-002"


def fixture():
    return {"tickets": [dict(id=1, shop="US-01", order="O2", sku="B-01", time=CTX["time"],
                             status="open", owner="case", urgent=False, reviewed=False,
                             safety_status="none", safety_owner="",
                             history=[dict(note=RAW, time=CTX["time"], action="receive", actor="case", username="case")],
                             returns=[])],
            "messages": [dict(id=1, ticket_id=1, identity="inbound-digest", time=CTX["time"], event="e1",
                              conversation="c1", data={"text": RAW}, attachment=FILE, status="unknown",
                              channel="manual", next_at="", attempts=1, alert="", receipts=[],
                              result={"translation": "原文译文", "citations": [dict(id=1, version=1)]})]}


def act(state, action, ctx=CTX, **body):
    return privacy.apply(state, action, body, ctx)


def test_audit_scoped_logged_and_ephemeral():
    state = fixture()
    for ctx in (dict(CTX, roles=["service"]), dict(CTX, demo=False), dict(CTX, shop="US-02")):
        with pytest.raises(PermissionError):
            act(state, "inspect_care", ctx, ticket_id=1, order="", reason="核对")
    for body in (dict(ticket_id=1, order="", reason=""), dict(ticket_id=1, order="O2", reason="核对"),
                 dict(ticket_id=True, order="", reason="核对")):
        with pytest.raises(ValueError):
            act(state, "inspect_care", **body)
    for ticket_id, order in ((1, ""), (None, "O2"), (None, "")):
        result = act(state, "inspect_care", ticket_id=ticket_id, order=order, reason="演练抽查")
        assert result["messages"][0]["data"]["text"] == RAW
        assert result["messages"][0]["result"]["translation"] == "原文译文"
    assert len(privacy.visible(state, CTX)["privacy_log"]) == 3
    assert not privacy.visible(state, dict(CTX, roles=["safety"]))
    assert RAW not in json.dumps(privacy.visible(state, CTX))


def test_separate_deadlines_and_hold_preserve_identity_for_deduplication():
    state = fixture()
    for invalid in (True, -1, 0.5, "90"):
        with pytest.raises(ValueError):
            act(state, "retention", dialogue=invalid, attachment=2, backup=3, reason="演练")
    with pytest.raises(ValueError):
        act(state, "purge", confirm=True)
    act(state, "retention", dialogue=1, attachment=2, backup=3, reason="演练")
    act(state, "private_copy", ticket_id=1, reason="封存演练")
    act(state, "hold", ticket_id=1, enabled=True, reason="待核")
    later = dict(CTX, time="2026-12-27T10:00:00+00:00")
    act(state, "purge", later, confirm=True)
    assert RAW in str(state["messages"]) and FILE in str(state["messages"])
    act(state, "hold", later, ticket_id=1, enabled=False, reason="已核")
    act(state, "purge", later, confirm=True)
    assert RAW not in str(state["messages"]) and FILE in str(state["messages"])
    assert RAW in str(state["copies"])
    assert state["messages"][0]["identity"] == "inbound-digest"
    act(state, "purge", dict(CTX, time="2026-12-28T10:00:00+00:00"), confirm=True)
    assert FILE not in str(state["messages"]) and state["copies"]
    act(state, "purge", dict(CTX, time="2026-12-29T10:00:00+00:00"), confirm=True)
    assert not state["copies"] and RAW not in str(state) and FILE not in str(state)


def test_maintenance_archive_has_no_raw_content_and_does_not_change_active_book():
    state = fixture()
    act(state, "private_copy", ticket_id=1, reason="备份演练")
    original = deepcopy(state)
    copy = privacy.for_backup(state)
    assert RAW not in str(copy) and FILE not in str(copy)
    assert copy["messages"][0]["identity"] == "inbound-digest"
    assert state == original
