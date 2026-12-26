"""FR-073、074、076 的合成工单适配。只登记证据，不执行退款或回补。"""
from collections import Counter
from datetime import datetime
from hashlib import sha256
from zoneinfo import ZoneInfo

from domains import PublicInputError
from finance.precision import sum_amounts
from service.rates import UNKNOWN_MARK
from service.returns import (
    AfterSalesSources, FundingRefund, RMA_STAGES, STAGE_DONE, RmaRecord, RmaRefundRecord,
    RmaStageRecord, summarize_after_sales, track_rma,
)


STAGES = dict(zip(("request", "authorize", "receive", "inspect", "dispose"), RMA_STAGES, strict=True))


def record(ticket, data, time):
    rows = ticket["returns"]
    stage, qty = data["stage"], data["qty"]
    if stage not in (*STAGES, "refund") or data["reason"] not in ("quality", "size", "other", "unknown"):
        raise PublicInputError("请选择已知阶段和原因分类。")
    if not rows and stage != "request":
        raise PublicInputError("请先登记一张退货申请。")
    if not all(isinstance(data[k], str) for k in ("evidence", "batch", "supplier", "amount", "currency")):
        raise PublicInputError("退货依据和金额须使用文本。")
    evidence = data["evidence"].strip()
    digest = sha256(evidence.encode()).hexdigest()
    if not evidence or any(
        r["stage"] == stage and (stage != "receive" or r["evidence_digest"] == digest)
        for r in rows
    ):
        raise PublicInputError("请提供有效、未重复的阶段证据。")
    if stage in ("request", "receive"):
        if type(qty) is not int or qty <= 0:
            raise PublicInputError("申请或实收件数须为正整数。")
        if stage == "receive" and qty + sum(r["qty"] for r in rows if r["stage"] == stage) > rows[0]["qty"]:
            raise PublicInputError("累计实收件数不可超过申请件数。")
    elif qty is not None:
        raise PublicInputError("仅申请或实收阶段填写件数。")
    if stage == "refund":
        if data["currency"] != "USD":
            raise PublicInputError("本次演示仅核对美元退款证据。")
        FundingRefund(data["amount"], data["currency"])
    elif data["amount"] or data["currency"]:
        raise PublicInputError("仅资金退款凭据可登记金额与币种。")
    rows.append(dict(data, evidence=evidence, evidence_digest=digest, time=time))


def visible(ticket):
    rows = ticket["returns"]
    facts = [dict(stage=r["stage"], qty=r["qty"], amount=r["amount"], currency=r["currency"],
                  reason=r.get("reason", "unknown"), time=r["time"], batch_linked=bool(r.get("batch")),
                  supplier_linked=bool(r.get("supplier"))) for r in rows]
    if not rows:
        return dict(returns=[], rma=None)
    # 公开关联仅使用本地生成的工单、退货与检验编号，绝不转述证据文本。
    pk = ticket["id"]
    refund = next((RmaRefundRecord(r["amount"], r["currency"]) for r in rows if r["stage"] == "refund"), None)
    stages = tuple(RmaStageRecord(STAGES[r["stage"]], STAGE_DONE) for r in rows if r["stage"] in STAGES)
    inspection = f"INS-{pk}" if any(r["stage"] == "inspect" for r in rows) else None
    result = track_rma(RmaRecord(f"RMA-{pk}", ticket["order"], f"RET-{pk}", stages, inspection, refund))
    return dict(returns=facts, rma=result.to_dict())


def _trends(tickets, timezone):
    """编号限本次视图。仅统计有申请证据的月份和关联，不输出名称或推断供应商责任。"""
    batches, suppliers, counts = {}, {}, Counter()

    def reference(table, name):
        name = (name or "").strip()
        return table.setdefault(name, len(table) + 1) if name else None

    for ticket in tickets:
        for row in ticket["returns"]:
            if row["stage"] != "request" or not row.get("evidence_digest"):
                continue
            date = datetime.fromisoformat(row["time"])
            if timezone:
                date = date.astimezone(ZoneInfo(timezone))
            counts[(date.strftime("%Y-%m"), ticket["sku"], row.get("reason") or "unknown",
                    reference(batches, row.get("batch")), reference(suppliers, row.get("supplier")))] += 1
    return [dict(month=month, sku=sku, reason=reason, batch_id=batch, supplier_id=supplier, requests=count)
            for (month, sku, reason, batch, supplier), count in counts.items()]


def summary(tickets, timezone):
    facts = [row for ticket in tickets for row in ticket["returns"]]
    requests = [r for r in facts if r["stage"] == "request"]
    receipts = [r for r in facts if r["stage"] == "receive"]
    paid = [FundingRefund(r["amount"], r["currency"]) for r in facts if r["stage"] == "refund"]
    sources = AfterSalesSources(
        return_requests=len(requests) or None,
        received_returns=sum(r["qty"] for r in receipts) if receipts else None,
        refund=FundingRefund(sum_amounts(p.amount for p in paid), "USD") if paid else None,
        closed_tickets=sum(t["status"] == "closed" for t in tickets),
    )
    # 演示订单仅有标识和来源，无可比履约数量和观察窗口。绝不把申请件数当作分母。
    return dict(metrics=summarize_after_sales(sources).to_dict(), rate=UNKNOWN_MARK,
                trends=_trends(tickets, timezone))
