"""受控工作台会话、授权与操作审计。"""
class PublicInputError(ValueError):
    """仅传入固定的表单提示。禁止插入请求值、业务原文或下游异常。"""
