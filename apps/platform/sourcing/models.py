from domains.models import Book


class SupplyBook(Book):
    """仅在同一授权仓组内联合分析。"""
