from domains.models import Book


class CareBook(Book):
    """仅保留一个已授权的合成客服空间。"""
