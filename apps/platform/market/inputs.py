"""FR-099 单份授权标准数据映射到九阶段工具。包内离线解析器只接收内存记录。

原工具的公开加载接口仅接受文件路径。此处集中复用相同的纯解析函数，
不接受客户端路径，不写临时文件，也不以包内合成样例补齐台账数据。
"""
from datetime import date
from decimal import Decimal
import re

from domains import PublicInputError
from research.competition import reviews
from research.competition.competitors import _parse_product
from research.competition.models import CategoryTreeResult, CompetitorAnalysisResult, PriceRange
from research.margin import FbaFeeEntry, FbaFeeTable
from research.market import MarketSample, MarketSampleItem
from research.pipeline import MarginRequest, PipelineSample, PipelineTools, SourcingRequest
from research.score import SupplyRequirement, TrendPoint, TrendSeries
from research.sourcing.keywords import _build_groups, _build_keyword
from research.sourcing.models import KeywordResearchResult, SupplierSourcingResult
from research.sourcing.suppliers import _parse_record, _to_supplier

from .sources import DATASETS, day, number, price, text


def _months(as_of):
    current = date.fromisoformat(as_of)
    end = current.year * 12 + current.month - 1
    return [f"{i // 12:04}-{i % 12 + 1:02}" for i in range(end - 24, end)]


def complete_sample():
    """FR-012 ACC-132～137 的 30 件具名商品、五份月销估计与两份报价。"""
    brands = ["Alpha"] * 8 + ["Beta"] * 6 + ["Gamma"] * 4 + [f"Solo{i}" for i in range(12)]
    competitors = [dict(asin=f"B{i:09}", brand=brand, title=f"饮水机 {i}", price="32", rating="4",
                        review_count=[160, 240, 360, 440, 1000][i-1] if i <= 5 else None,
                        bsr=None, period="month") for i, brand in enumerate(brands, 1)]
    return dict(
        competitors=competitors,
        trend=[dict(month=m, value=50 if i < 12 else 55) for i, m in enumerate(_months("2026-09-30"))],
        reviews=[dict(asin="B000000001", rating=4, sentiment="positive", text="安静")],
        keywords=["宠物饮水机", "pet water fountain"],
        quotes=[dict(supplier_id=f"S{i}", name=f"演练供应商{i}", platform="Alibaba", price=p, currency="USD",
                     spec="2L", min_order_qty=100, unit="件", store_rating="4.6", total_revenue="98000")
                for i, p in enumerate(("4.20", "7.25"), 1)],
        expenses=dict(price="40", cost="12", shipping_fee="3.25", tax_rate="0.0625", storage_fee="1",
                      category="家居厨房", size_tier="小号标准", fulfillment_fee="5.00",
                      fee_version="us-fba-2026.1", effective_from="2026-01-01", effective_to="2026-12-31",
                      target_price="10", quantity=200),
    )


def _only(row, keys):
    if not isinstance(row, dict) or row.keys() - set(keys.split()):
        raise PublicInputError("请核对授权文件的标准字段")


def _competitors(rows, keyword, source, observed):
    seen, products, listings = set(), [], []
    for row in rows:
        _only(row, "asin title brand price rating review_count period bsr")
        asin = text(row, "asin").upper()
        if not re.fullmatch("[A-Z0-9]{10}", asin):
            raise PublicInputError("请核对 Amazon ASIN")
        if asin in seen:
            continue
        item = _parse_product(row | dict(asin=asin, price=price(row)), seen)
        products.append(item)
        listings.append(MarketSampleItem(asin, item.title, item.price, item.rating, item.review_count, item.brand))
    prices = [p.price for p in products]
    ratings = [p.rating for p in products if p.rating is not None]
    market = MarketSample(tuple(listings), available=bool(products), source=source, data_updated_at=observed)
    analysis = CompetitorAnalysisResult(
        site="US", keyword=keyword, competitors=tuple(products), asins=tuple(p.asin for p in products),
        price_range=PriceRange(min(prices, default=None), max(prices, default=None)),
        avg_rating=sum(ratings) / len(ratings) if ratings else None,
        confidence="Medium" if products else "Low", source=source,
    )
    return market, analysis


def _reviews(rows, asins):
    for row in rows:
        _only(row, "asin rating sentiment text")
    parsed = reviews._parse_reviews(dict(reviews=rows), require_asin=True)
    matches = tuple(r for r in parsed if r.asin in asins)
    if matches:
        return reviews._analyze(matches, asins=asins, site="US", simulated=False)
    return reviews._empty_result(asins=asins, site="US", message="缺少同范围评论")


def _keywords(rows, keyword, source):
    words = tuple(dict.fromkeys(text({"word": word}, "word") for word in rows))
    items = tuple(_build_keyword(w, None, None, data_label=source, is_preset=False) for w in words[:20])
    return KeywordResearchResult(
        seed_keyword=keyword, site="US", max_keywords=20, keywords=items, groups=_build_groups(items),
        data_source=source, fallback_used=False, confidence="Medium" if items else "Low",
        total_before_truncation=len(words), truncated=len(words) > 20, message="" if items else "未提供关键词",
    )


def _suppliers(rows, keyword, source):
    items = []
    for i, row in enumerate(rows, 1):
        _only(row, "supplier_id name platform price currency spec min_order_qty unit store_rating total_revenue")
        if row.get("unit") != "件" or row.get("currency") != "USD":
            raise PublicInputError("报价请按美元每件提供")
        quote = _parse_record(row | dict(contact_info="未留存", product_url="未留存"), i)
        items.append(_to_supplier(quote))
    return SupplierSourcingResult(
        product_name=keyword, platform=None, suppliers=tuple(items), groups=(), price_range=None,
        comparison_mode="single_currency", unified_currency="USD", exchange_rate=None,
        confidence="Medium" if items else "Low", message="" if items else "无报价文件", data_source=source,
    )


def _expenses(expenses, scope, source):
    _only(expenses, "price cost shipping_fee tax_rate storage_fee category size_tier fulfillment_fee "
                    "fee_version effective_from effective_to target_price quantity")
    request = None
    if "target_price" in expenses and "quantity" in expenses:
        request = SupplyRequirement(scope["keyword"], scope["spec"], Decimal(price(expenses, "target_price")),
                                    number(expenses, "quantity"))
    args = {k: expenses.get(k) for k in ("price", "cost", "shipping_fee", "tax_rate", "storage_fee",
                                        "category", "size_tier")}
    for key in ("price", "cost", "shipping_fee", "tax_rate", "storage_fee"):
        if args[key] is not None:
            args[key] = price(expenses, key, allow_zero=key != "price")
    table = None
    if "fulfillment_fee" in expenses:
        entry = FbaFeeEntry("US", text(expenses, "category"), text(expenses, "size_tier"),
                            day(expenses, "effective_from"), day(expenses, "effective_to"),
                            Decimal(price(expenses, "fulfillment_fee")))
        table = FbaFeeTable(text(expenses, "fee_version"), (entry,), source=source)
    return (MarginRequest(**args, fee_table=table, effective_on=scope["observed"]),
            SourcingRequest(product_name=scope["keyword"], requirement=request))


def prepare(dataset, scope, source):
    if not isinstance(dataset, dict) or dataset.keys() - set(DATASETS):
        raise PublicInputError("请提供标准调研数据")
    keyword, observed = scope["keyword"], scope["observed"]
    for key in DATASETS[:-1]:
        if not isinstance(dataset.get(key, []), list):
            raise PublicInputError("调研记录应为数组")
    months = _months(observed)
    trend = {}
    for row in dataset.get("trend", []):
        _only(row, "month value")
        month = text(row, "month")
        if month in trend:
            raise PublicInputError("趋势月份重复")
        trend[month] = row["value"]
    points = tuple(TrendPoint(m, trend[m]) for m in months if m in trend)
    market, competitors = _competitors(dataset.get("competitors", []), keyword, source, observed)
    comments = _reviews(dataset.get("reviews", []), competitors.asins)
    words = _keywords(dataset.get("keywords", []), keyword, source)
    suppliers = _suppliers(dataset.get("quotes", []), keyword, source)
    margin, sourcing = _expenses(dataset.get("expenses", {}), scope, source)
    if not suppliers.available:
        sourcing = None
    sample = PipelineSample(
        market=market, trend=TrendSeries(points), trend_start_month=months[0], trend_end_month=months[-1],
        trend_data_updated_at=observed, margin=margin, sourcing=sourcing,
    )
    tools = PipelineTools(
        category=lambda *a, **kw: CategoryTreeResult(None, None, (), False, "未提供类目树", source=source),
        competitors=lambda **kw: competitors, reviews=lambda *a, **kw: comments,
        keywords=lambda *a, **kw: words, suppliers=lambda *a, **kw: suppliers,
    )
    return sample, tools
