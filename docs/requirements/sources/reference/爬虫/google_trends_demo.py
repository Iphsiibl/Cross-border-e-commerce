"""
Google Trends 趋势分析测试页面
本程序是根据原项目 GoogleTrendsProvider 重构的独立 Streamlit 测试版本。
安装依赖：python -m pip install -r requirements_google_trends.txt
运行方式：streamlit run google_trends_demo.py
程序整体执行流程：
    1. 用户输入关键词，选择目标市场和时间范围。
    2. GoogleTrendsProvider.fetch() 创建 pytrends 请求对象。
    3. 调用 Google Trends 接口，获取关键词在指定时间范围内的热度数据。
    4. 将原始数据整理为月度数据，便于进行趋势分析。
    5. 计算整体趋势方向、前后两个时期的平均热度变化率。
    6. 找出热度最高的月份，生成分析结果。
    7. 将分析结果交给 Streamlit 页面，用于绘制趋势图、展示指标和导出 CSV。
核心设计思路：
    GoogleTrendsProvider 负责数据获取和指标计算；
    Streamlit 负责用户交互与页面展示；
    Pandas 负责数据处理，Plotly Express 负责图表绘制。
说明：
    - 本页面直接复用与原项目一致的 pytrends 请求方式和指标计算逻辑。
    - 支持关键词、市场、时间范围、代理环境变量、趋势图、指标说明及 CSV 导出。
    - Google Trends 返回 429 时，本页面不会自动高频重试；请暂停一段时间后再试。
"""

# 启用延迟处理类型注解。
# 例如 Optional[dict[str, Any]] 用于描述函数可能返回字典或 None。
from __future__ import annotations

# os 用于读取系统环境变量。
# 本程序主要通过 HTTPS_PROXY 和 HTTP_PROXY 获取网络代理配置。
import os

# datetime 用于生成数据获取时间戳。
from datetime import datetime

# Any 表示任意类型，Optional 用于表示一个值可能为指定类型，也可能为 None。
from typing import Any, Optional

# pandas 是 Python 常用的数据分析库。
# 本程序通过 DataFrame 处理 Google Trends 返回的时间序列数据。
import pandas as pd

# plotly.express 是 Plotly 提供的高级绘图接口。
# 可以使用较少的代码绘制交互式折线图等图表。
import plotly.express as px

# Streamlit 用于构建交互式数据分析网页。
import streamlit as st

# ============================================================
# 一、市场配置：MARKETPLACES
# ============================================================
# 保存不同市场对应的界面名称、Google Trends 语言参数和地区代码。
# 每个市场包含三个字段：
#   label：用于界面展示的市场名称。
#   hl：Google Trends 请求使用的界面语言参数。
#   geo：Google Trends 用于限制地区的国家或地区代码。
# 例如：
#   US 的 geo 为空字符串，表示不通过该参数限制到某个国家。
#   JP 的 geo 为 JP，表示请求日本地区的趋势数据。
# 注意：
#   hl 是界面语言参数，geo 是趋势数据的地区筛选参数，
#   两者含义不同，不应混为一谈。
# 这份字典主要为页面及市场配置提供映射。
# 实际 fetch() 方法中的语言和地区参数分别由对应代码构造。
MARKETPLACES = {
    "US": {"label": "美国 (US)", "hl": "en-US", "geo": ""},
    "UK": {"label": "英国 (UK)", "hl": "uk-UK", "geo": "GB"},
    "DE": {"label": "德国 (DE)", "hl": "de-DE", "geo": "DE"},
    "JP": {"label": "日本 (JP)", "hl": "jp-JP", "geo": "JP"},
    "CA": {"label": "加拿大 (CA)", "hl": "ca-CA", "geo": "CA"},
}


# ============================================================
# 二、Google Trends 数据提供类
# ============================================================
class GoogleTrendsProvider:
    """
    Google Trends 数据提供类。
    这个类封装了数据获取、时间序列处理和趋势指标计算逻辑。
    可以把它理解为整个分析流程中的业务核心：
        fetch()：负责获取数据并组织最终分析结果。
        _to_monthly()：将原始热度序列整理为月度数据。
        _compute_direction()：判断热度整体是上升、下降还是稳定。
        _compute_growth()：计算前后两个时期的平均热度变化率。
        _compute_peak_months()：找出热度最高的月份。
    通过将这些功能集中到一个类中，页面代码就不必直接处理
    所有请求细节和数学计算，从而实现数据获取、指标计算与界面展示的分离。
    """

    # 不同市场对应的数据来源描述。
    # 该字典主要用于给分析结果添加来源标签，方便页面展示。
    DATA_SOURCE_LABEL = {
        "US": "Google Trends（美国）",
        "UK": "Google Trends（英国）",
        "DE": "Google Trends（德国）",
        "JP": "Google Trends（日本）",
        "CA": "Google Trends（加拿大）",
    }

    def fetch(
        self,
        keyword: str,
        marketplace: str = "US",
        timeframe: str = "12m",
    ) -> Optional[dict[str, Any]]:
        """
        获取 Google Trends 数据并计算趋势指标。
        参数：
            keyword：
                要分析的搜索关键词，例如 "wireless mouse"。
            marketplace：
                目标市场代码，例如 US、UK、JP。
                默认使用美国市场。
            timeframe：
                趋势分析的时间范围。
                默认 12m，表示最近 12 个月。
        返回：
            成功时返回包含趋势指标和时间序列的字典。
            获取不到有效数据或发生异常时返回 None。
        返回字典的主要字段：
            direction：趋势方向，up、down 或 stable。
            growth：前后两个时期的平均热度变化率。
            yoy_growth：与 growth 使用相同的计算结果。
            evidence：保存计算使用的分期数据及平均值。
            formula：用于展示变化率的计算公式。
            peak_months：热度最高的月份。
            data：可用于绘图的日期和热度值。
            source：数据来源标签。
            confidence：程序设定的置信度标签。
            data_timestamp：生成结果时记录的 UTC 时间。
            keyword、marketplace、timeframe：本次分析的输入信息。
        主要流程：
            1. 导入 pytrends。
            2. 读取代理环境变量。
            3. 创建 TrendReq 请求对象。
            4. 构造请求参数并获取时间序列。
            5. 清理数据，转换为月度热度。
            6. 计算趋势方向、变化率和高峰月份。
            7. 组织返回结果。
            8. 捕获异常并返回 None。
        注意：
            Google Trends 的热度通常是相对归一化指数，而不是绝对搜索次数。
            因此，下面计算的变化率反映的是本次数据中相对热度均值的变化，
            不能直接解释为实际搜索量或市场销量的同比变化。
        """
        try:
            # 在函数内部导入 TrendReq。
            # TrendReq 是 pytrends 提供的请求接口，
            # 用于设置语言、时间范围、地区等参数并获取趋势数据。
            # 延迟导入意味着只有执行 fetch() 时才会导入 pytrends。
            # 如果当前环境没有安装 pytrends，导入异常也会被下面的
            # except Exception 捕获，并使函数返回 None。
            from pytrends.request import TrendReq

            # 读取系统环境变量中的代理配置。
            # os.getenv("HTTPS_PROXY")：
            #     优先获取 HTTPS 请求代理。
            # 如果 HTTPS_PROXY 没有设置或为空，则尝试 HTTP_PROXY。
            # 如果两个变量都没有可用值，则使用 None，
            # 表示这里不显式配置代理。
            # 代理是否可用，还取决于代理服务本身和当前网络环境。
            proxy = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY") or None
            # 创建 pytrends 请求对象。
            pytrends = TrendReq(
                # hl 用于指定 Google Trends 的界面语言。
                # 美国市场使用 en-US；
                # 其他市场使用 f"{marketplace.lower()}-{marketplace}"。
                # 例如：
                #   UK -> uk-UK
                #   DE -> de-DE
                #   JP -> jp-JP
                # 这里保留原项目的构造方式。
                # 注意，语言代码是否符合 Google Trends 的实际要求，
                # 需要根据 pytrends 版本和服务端行为验证。
                hl=(
                    "en-US"
                    if marketplace == "US"
                    else f"{marketplace.lower()}-{marketplace}"
                ),
                # 请求超时时间设置为 15 秒。
                # 请求超过规定时间时，可能发生超时异常。
                timeout=15,
                # requests_args 用于向底层 HTTP 请求传递额外参数。
                # 如果存在代理，就分别为 HTTP 和 HTTPS 设置代理地址。
                # 如果没有代理，就传入空字典，不额外指定代理参数。
                requests_args=(
                    {"proxies": {"https": proxy, "http": proxy}} if proxy else {}
                ),
            )
            # 从 _GEO_MAP 中取得目标市场的地区代码。
            # 如果没有对应的市场代码，则默认使用空字符串。
            # geo 是地区过滤参数，与上面的 hl 语言参数不同。
            geo = _GEO_MAP.get(marketplace, "")
            # 将关键词整理为列表。
            # pytrends 的 build_payload() 要求关键词以列表形式传入。
            # 如果 keyword 是字符串，就将它包装成只有一个元素的列表。
            # 如果 keyword 本身不是字符串，则保留原值。
            # 当前函数的类型注解声明 keyword 为 str，
            # 因此常规调用通常会执行 [keyword] 这个分支。
            kw = [keyword] if isinstance(keyword, str) else keyword
            # 将本程序使用的时间范围标识转换成 pytrends 接受的格式。
            # 例如 12m 会转换为 today 12-m。
            tf = _timeframe_to_pytrends(timeframe)
            # 设置本次 Google Trends 查询参数。
            pytrends.build_payload(
                kw,  # 一个或多个待查询的关键词。
                cat=0,  # Google Trends 分类，0 表示所有类别。
                timeframe=tf,  # 查询的时间范围。
                geo=geo,  # 地区过滤条件。
                gprop="",  # 不指定特殊搜索属性，使用默认网页搜索趋势。
            )
            # 获取关键词在指定时间范围内的热度时间序列。
            # 返回值通常是 Pandas DataFrame：
            #   - 行索引通常代表日期或时间。
            #   - 关键词对应的列包含该关键词的热度指数。
            #   - 某些版本或响应中还可能包含 isPartial 列。
            # Google Trends 的数值通常是归一化后的相对热度指数，
            # 并不直接等于实际搜索次数。
            df = pytrends.interest_over_time()
            # 检查是否拿到了有效的数据表。
            # df is None：没有返回 DataFrame。
            # df.empty：返回了 DataFrame，但里面没有数据。
            # 两种情况都无法继续计算指标，因此返回 None。
            if df is None or df.empty:
                return None
            # isPartial 表示部分时间段的数据可能尚未完整。
            # 如果存在这一列，就将它从 DataFrame 中删除。
            # 原因： 后续只需要数值热度序列，不需要把这个布尔标记
            # 当作普通的趋势数值来处理。
            if "isPartial" in df.columns:
                df = df.drop(columns=["isPartial"])
            # 提取第一个关键词对应的热度序列。
            # kw[0] 是本次关键词列表中的第一个关键词。
            # 如果该关键词不在 DataFrame 的列名中，就返回空列表。
            # tolist() 将 Pandas Series 转成普通 Python 列表。
            values = df[kw[0]].tolist() if kw[0] in df.columns else []
            # 如果没有提取到数值，就无法继续计算。
            if not values:
                return None
            # 将关键词的原始时间序列转换成月度数据。
            # Google Trends 返回的时间粒度会随查询范围等因素变化，
            # 因此这里统一整理为月度序列，便于进行后续分析。
            monthly = self._to_monthly(df[kw[0]])
            # 如果月度转换失败，或者结果为空，就停止处理。
            if not monthly:
                return None
            # 计算整体趋势方向。
            # 返回 up、down 或 stable。
            direction = self._compute_direction(monthly)
            # 计算前后两个时期的平均热度变化率。
            # growth：
            #     计算得到的百分比变化率。
            # evidence：
            #     保存前后时期的数据及各自的平均值。
            # formula：
            #     用于展示变化率的计算公式字符串。
            growth, evidence, formula = self._compute_growth(monthly)
            # 找出月度热度最高的月份，最多返回前三名。
            peak_months = self._compute_peak_months(monthly)
            # 将所有分析结果整理成统一的字典。
            # 页面可以直接根据键名获取对应的指标或绘图数据。
            return {
                # 趋势方向：up、down 或 stable。
                "direction": direction,
                # 前后两个时期平均热度的变化率，单位为百分比。
                "growth": growth,
                # 这里直接复用 growth 的数值。
                # 尽管字段名是 yoy_growth，但当前计算方法实际上是
                # 将序列前半段与后半段比较，并不保证是严格的同比计算。
                "yoy_growth": growth,
                # 计算过程的证据数据，包括分期数值和平均值。
                "evidence": evidence,
                # 用于解释变化率的公式文本。
                "formula": formula,
                # 热度最高的月份列表。
                "peak_months": peak_months,
                # 将月度序列转换为列表，便于页面绘图或导出。
                # 每个元素是一个字典：
                #   date：日期的字符串形式。
                #   value：对应月份的热度值，保留一位小数。
                # round(float(v), 1) 的作用是先转换成浮点数，
                # 再将数值保留一位小数。
                "data": [
                    {"date": str(d), "value": round(float(v), 1)}
                    for d, v in monthly.items()
                ],
                # 根据市场代码生成来源标签。
                # 如果没有找到对应市场，就使用通用标签。
                "source": self.DATA_SOURCE_LABEL.get(marketplace, "Google Trends"),
                # 这里是程序预设的标签，不是通过统计模型计算出的置信度。
                # 因此不能将 Medium 理解为经过验证的统计置信水平。
                "confidence": "Medium",
                # 记录结果生成时的 UTC 时间，格式为 ISO 风格的字符串。
                # strftime 将 datetime 对象格式化为指定文本。
                # 注意：这里使用的是 datetime.utcnow()，
                # 记录的是 UTC 时间，而不是用户本地时间。
                "data_timestamp": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                # 保存本次分析使用的关键词、市场和时间范围。
                # 页面可以据此展示查询条件或用于结果导出。
                "keyword": keyword,
                "marketplace": marketplace,
                "timeframe": timeframe,
            }
        except Exception as exc:
            # 捕获数据获取和计算过程中发生的普通异常。
            # 例如：
            #   - pytrends 没有安装。
            #   - 网络连接失败。
            #   - Google Trends 返回异常响应。
            #   - 数据列缺失。
            #   - 后续数据处理发生错误。
            # 保存异常对象，便于页面读取具体错误信息。
            # 当前代码没有在这里自动重试，避免在服务端限流时
            # 进一步增加请求压力。
            # 注意：self.last_error 没有在本类的 __init__ 中显式初始化。
            # 这里保留原有写法，没有新增初始化逻辑。
            self.last_error = exc
            # 返回 None，告诉调用方本次分析没有成功生成结果。
            return None

    def _to_monthly(self, series) -> dict:
        """
        将原始热度时间序列转换为月度数据。
        参数：
            series：Pandas Series，索引通常表示时间，值表示热度指数。
        返回：
            字典形式的月度热度数据。
        处理流程：
            1. 判断索引是否支持 to_period()。
            2. 如果支持，按月份分组并计算月平均值。
            3. 否则尝试使用 resample() 按月重采样。
            4. 将数值 0 替换成 NaN。
            5. 使用 interpolate() 对缺失值进行插值。
            6. 使用 fillna(0) 将剩余缺失值填成 0。
            7. 将结果转换成普通字典。
        为什么要统一成月度数据？
            统一时间粒度后，可以更方便地比较前后两个时期的平均热度，
            也便于在趋势图中展示长期变化。
        注意：
            Google Trends 的 0 可能具有实际含义，也可能反映极低热度或数据限制。
            当前实现会将 0 先替换为缺失值，再进行插值或填零。
            这是一种数据处理策略，并不意味着原始的 0 一定是缺失数据。
        """
        try:
            # 导入 NumPy，用于创建 NaN 等数值处理工具。
            # NaN 表示缺失值或无法表示的数值。
            import numpy as np

            # 判断索引对象是否支持 to_period()。
            # to_period("M") 可以把具体日期转换为对应的月份周期。
            # 例如，同一个月中的不同日期都会映射到同一个月度周期。
            if hasattr(series.index, "to_period"):
                # 按月份分组，对同一个月内的所有数据计算平均值。
                # groupby(series.index.to_period("M"))：
                #     将索引映射为月份周期后，按月份分组。
                # mean()：
                #     对每个月的热度值求平均。
                # 如果原始数据是每日数据，这一步会将每日数值聚合为月均值。
                monthly = series.groupby(series.index.to_period("M")).mean()
            else:
                # 如果索引不支持 to_period()，则尝试使用 Pandas 重采样。
                # "ME" 表示月末频率。
                # resample("ME").mean() 会按月分组，并计算每个月的平均值。
                # 该分支要求索引能够支持相应的重采样操作。
                monthly = series.resample("ME").mean()
            # 处理零值和缺失值。
            # 第一步：replace(0, np.nan)
            #     将值为 0 的元素暂时视为缺失值。
            # 第二步：interpolate()
            #     对可以插值的缺失位置进行插值。
            #     默认的线性插值通常依据相邻有效数据进行估算。
            # 第三步：fillna(0)
            #     将插值后仍然缺失的值填为 0。
            # 这三步是当前项目定义的数据清洗策略。
            monthly = monthly.replace(0, np.nan).interpolate().fillna(0)
            # 将 Pandas Series 转成普通字典。
            # 字典的键为月份索引，值为对应的月度热度。
            return monthly.to_dict()
        except Exception:
            # 如果转换过程中出现异常，就返回空字典。
            # 调用方会通过 if not monthly 判断本次数据是否可用。
            return {}

    def _compute_direction(self, monthly: dict) -> str:
        """
        根据月度热度序列，判断整体趋势方向。
        返回值：
            up：后半段平均热度比前半段高出 10% 以上。
            down：后半段平均热度比前半段低 10% 以上。
            stable：没有达到上述判断条件，或者数据太少。
        算法步骤：
            1. 数据少于 4 个点时，直接返回 stable。
            2. 将月度序列转换为列表。
            3. 按数据数量的中间位置分成前后两段。
            4. 分别计算两段的平均热度。
            5. 将后半段均值与前半段均值比较。
        注意：
            这是一个基于前后两段均值的简单分类算法。
            它不考虑回归斜率、季节性、波动程度或统计显著性。
            因此 up 不代表每个月都在上涨，down 也不代表每个月都在下降。
        """
        # 至少需要 4 个数据点，才执行前后两段的比较。
        if len(monthly) < 4:
            return "stable"
        # 将字典的值转换成列表。
        # 按照字典当前的迭代顺序，保留原始数据的排列顺序。
        values = list(monthly.values())
        # 计算中间分界位置。
        # // 是整除运算，结果为不大于真实商的整数。
        # 例如，数据点数量为 12 时，half 为 6。
        # 前 6 个数据点属于 earlier，后 6 个数据点属于 recent。
        half = len(values) // 2
        # 计算后半段的平均热度。
        # 如果后半段为空，则使用 0 作为默认值。
        recent = sum(values[half:]) / len(values[half:]) if values[half:] else 0
        # 计算前半段的平均热度。
        # 如果前半段为空，则使用 0 作为默认值。
        earlier = sum(values[:half]) / len(values[:half]) if values[:half] else 0
        # 只有前半段均值大于 0，才进行比例比较。
        # 如果 recent > earlier * 1.1：
        #     后半段均值比前半段高出 10% 以上，判定为上升。
        if earlier > 0 and recent > earlier * 1.1:
            return "up"
        # 如果 recent < earlier * 0.9：
        #     后半段均值比前半段低出 10% 以上，判定为下降。
        if earlier > 0 and recent < earlier * 0.9:
            return "down"
        # 其他情况统一判定为稳定。
        # 这里的 stable 仅表示未触发上升或下降条件，
        # 并不意味着整个时间序列没有波动。
        return "stable"

    def _compute_growth(self, monthly: dict) -> tuple[float, dict[str, Any], str]:
        """
        计算前后两个时期的平均热度变化率，并返回计算依据。
        返回值包含三个部分：
            growth：变化率百分比。
            evidence：前后时期的数据和平均热度。
            formula：可用于页面展示的公式字符串。
        计算公式：
            变化率 = (后半段平均热度 - 前半段平均热度)
                     / 前半段平均热度 × 100%
        例如：
            前半段平均热度为 40。
            后半段平均热度为 60。
            变化率 = (60 - 40) / 40 × 100% = 50%。
        注意：
            这里比较的是时间序列前后两半，而不是自动寻找相隔 12 个月的两个时期。
            因此，即使返回结果中字段名是 yoy_growth，
            该数值也不能直接视为严格意义上的同比增长率。
        """
        # 将月度字典转换为键值对列表。
        # 每个元素由月份和对应热度值组成。
        items = list(monthly.items())
        # 根据数据总量确定前后两段的分界点。
        half = len(items) // 2
        # 前半段作为 earlier_period。
        # dict() 将对应的键值对列表转换为字典。
        earlier_items = dict(items[:half])
        # 后半段作为 recent_period。
        recent_items = dict(items[half:])
        # 分别提取两个时期的热度值。
        earlier_vals = list(earlier_items.values())
        recent_vals = list(recent_items.values())
        # 计算前半段平均值。
        # 如果列表非空，则用总和除以元素数量。
        # 如果列表为空，则将平均值设为 0。
        avg_earlier = sum(earlier_vals) / len(earlier_vals) if earlier_vals else 0
        # 计算后半段平均值。
        avg_recent = sum(recent_vals) / len(recent_vals) if recent_vals else 0
        # 保存变化率的计算依据。
        # earlier_period 和 recent_period：
        #     保存每个时期的日期及热度数值。
        # earlier_avg 和 recent_avg：
        #     保存两个时期的平均热度。
        # 这里的 round(..., 1) 或 round(..., 2) 用于控制展示精度。
        # 它不会改变前面计算平均值时所使用的原始数值。
        evidence = {
            "earlier_period": {
                str(d): round(float(v), 1) for d, v in earlier_items.items()
            },
            "recent_period": {
                str(d): round(float(v), 1) for d, v in recent_items.items()
            },
            "earlier_avg": round(avg_earlier, 2),
            "recent_avg": round(avg_recent, 2),
        }
        # 如果前半段平均值为 0，就不能直接作为分母计算百分比变化率。
        # 为避免除零错误，当前实现返回 0.0，
        # 同时用公式文本说明为什么无法计算。
        # 注意：返回 0.0 不代表实际变化率一定为 0%，
        # 而是表示当前算法在这种情况下不计算有效变化率。
        if avg_earlier == 0:
            return 0.0, evidence, "N/A (earlier average is 0)"
        # 根据公式计算平均热度的百分比变化。
        # 先计算后半段均值减去前半段均值，
        # 再除以前半段均值，最后乘以 100 转成百分比。
        # round(..., 1) 将结果保留一位小数。
        # 正数表示后半段平均热度更高；
        # 负数表示后半段平均热度更低；
        # 接近 0 则表示两段均值比较接近。
        growth = round((avg_recent - avg_earlier) / avg_earlier * 100, 1)
        # 生成公式字符串，方便页面将计算过程展示给用户。
        # :.1f 表示将数值格式化为保留一位小数的字符串。
        # × 100 是公式文本中的乘法符号。
        formula = (
            f"({avg_recent:.1f} - {avg_earlier:.1f}) / "
            f"{avg_earlier:.1f} × 100 = {growth}%"
        )
        # 返回变化率、计算依据和公式。
        return growth, evidence, formula

    def _compute_peak_months(self, monthly: dict) -> list[dict[str, Any]]:
        """
        找出热度最高的月份，最多返回 3 个结果。
        返回列表中，每个元素包含：
            rank：排名，从 1 开始。
            month：月份数字，1 到 12。
            year：年份。
            label：原始日期或月份标签。
            value：对应的月度热度值。
        算法步骤：
            1. 检查数据量是否足够。
            2. 将所有月份按热度值从高到低排序。
            3. 只取前三个结果。
            4. 从日期索引中提取年份和月份。
            5. 组织成适合页面展示的字典。
        """
        # 少于 3 个月的数据不执行高峰月份分析。
        # 这里的规则是直接返回空列表。
        if len(monthly) < 3:
            return []
        # 按每个键值对中的热度值排序。
        # key=lambda x: x[1]：
        #     x 是一个 (月份, 热度值) 元组，x[1] 表示热度值。
        # reverse=True：
        #     按照从大到小的顺序排列。
        # 排序后，热度最高的月份排在最前面。
        sorted_items = sorted(monthly.items(), key=lambda x: x[1], reverse=True)
        # 保存最终的高峰月份结果。
        peaks = []
        # 只遍历排序后的前三个元素。
        for dt, val in sorted_items[:3]:
            try:
                # 将日期索引转换为字符串。
                # label 主要用于保存原始日期或月份的文本表示。
                label = str(dt)
                # 提取月份。
                # 如果 dt 本身具有 month 属性，就直接读取。
                # 例如，Pandas 的日期对象可能提供该属性。
                # 否则，尝试把日期字符串按 "-" 拆分，
                # 并将第二部分转换成整数。
                # 例如：  "2026-07" -> ["2026", "07"] -> 7
                month = (
                    int(dt.month) if hasattr(dt, "month") else int(label.split("-")[1])
                )
                # 提取年份。
                # 如果日期对象有 year 属性，就直接读取；
                # 否则，将日期字符串按 "-" 拆分并读取第一部分。
                year = int(dt.year) if hasattr(dt, "year") else int(label.split("-")[0])
                # 组织单个高峰月份的数据。
                peaks.append(
                    {
                        # 使用当前结果列表长度加 1 作为排名。
                        # 第一个结果为第 1 名，第二个为第 2 名，以此类推。
                        "rank": len(peaks) + 1,
                        # 月份数字，例如 7 表示 7 月。
                        "month": month,
                        # 年份，例如 2026。
                        "year": year,
                        # 日期或月份的字符串标签。
                        "label": label,
                        # 当前月份的热度值，保留一位小数。
                        "value": round(float(val), 1),
                    }
                )
            # 如果日期字符串不符合预期，可能出现 ValueError 或 IndexError。
            # 例如：
            #   - 年份或月份不能转换为整数。
            #   - 字符串拆分后不存在预期的部分。
            # 这里跳过解析失败的日期，继续处理其他月份。
            except (ValueError, IndexError):
                pass
        # 返回解析成功的高峰月份列表。
        return peaks


# ============================================================
# 三、地区代码映射
# ============================================================
# 保存市场代码到 Google Trends geo 参数的映射。
#
# 这里与上面的 MARKETPLACES 字典用途不同：
#   MARKETPLACES 同时包含页面标签、语言和地区等信息；
#   _GEO_MAP 只用于 fetch() 中快速取得地区参数。
#
# 美国的 geo 为空字符串，表示不通过 geo 指定特定国家。
# 其他市场使用对应的地区代码。
_GEO_MAP = {"US": "", "UK": "GB", "DE": "DE", "JP": "JP", "CA": "CA"}


# ============================================================
# 四、时间范围转换函数
# ============================================================
def _timeframe_to_pytrends(timeframe: str) -> str:
    """
    将本程序使用的时间范围标识转换成 pytrends 支持的格式。
    参数：
        timeframe：程序内部使用的时间范围标识。
    返回：
        pytrends 使用的时间范围字符串。
    对应关系：
        3m  -> today 3-m
        6m  -> today 6-m
        12m -> today 12-m
        5y  -> today 5-y
    为什么需要这个函数？
        页面通常使用简短的 3m、6m、12m、5y 作为选项。
        而 pytrends 接口使用的是另一种时间范围表达方式。
        通过集中转换，可以让页面输入和底层接口参数保持分离。
    注意：
        这里使用的是相对于当前日期的滚动时间范围，
        不是固定的自然季度、自然年或某个指定的起止日期。
    """
    # 定义内部时间标识与 pytrends 时间参数之间的映射。
    mapping = {
        "3m": "today 3-m",
        "6m": "today 6-m",
        "12m": "today 12-m",
        "5y": "today 5-y",
    }
    # 根据传入的 timeframe 取得对应参数。
    # 如果没有找到对应的键，就默认使用最近 12 个月。
    return mapping.get(timeframe, "today 12-m")


def main() -> None:
    st.set_page_config(
        page_title="Google Trends 趋势分析", page_icon="📈", layout="wide"
    )
    st.title("📈 Google Trends 趋势分析测试")
    st.caption("基于原项目 GoogleTrendsProvider 的独立测试页面")

    st.info(
        "兴趣度指数通常为 0–100，表示所选地区和时间范围内的相对热度，不代表实际搜索量。"
        "如果返回 HTTP 429，请暂停请求一段时间；页面不会自动重复请求。"
    )

    with st.sidebar:
        st.header("查询设置")
        keyword = st.text_input("查询关键词", value="wireless headphones")
        marketplace = st.selectbox(
            "目标市场",
            options=list(MARKETPLACES),
            format_func=lambda code: MARKETPLACES[code]["label"],
        )
        timeframe = st.selectbox(
            "时间范围",
            options=["3m", "6m", "12m", "5y"],
            index=2,
            format_func=lambda value: {
                "3m": "最近 3 个月",
                "6m": "最近 6 个月",
                "12m": "最近 12 个月",
                "5y": "最近 5 年",
            }[value],
        )
        st.caption("请求超时：15 秒（与原项目保持一致）")
        run_button = st.button("获取趋势数据", type="primary", use_container_width=True)

        with st.expander("代理配置说明"):
            proxy = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
            if proxy:
                st.write("检测到代理环境变量已设置。")
                st.code("HTTPS_PROXY / HTTP_PROXY = 已设置（地址已隐藏）")
            else:
                st.write("当前 Python 进程没有检测到 HTTPS_PROXY / HTTP_PROXY。")
                st.caption("如果原项目通过其他方式配置网络，请沿用原项目的启动方式。")

    if not run_button:
        st.markdown("""
            ### 使用步骤
            1. 输入关键词并选择目标市场。
            2. 选择时间范围。
            3. 点击 **获取趋势数据**。
            4. 查看月度趋势、增长指标和峰值月份。
            """)
        return

    if not keyword.strip():
        st.warning("请先输入关键词。")
        return

    provider = GoogleTrendsProvider()
    with st.spinner("正在请求 Google Trends，请稍候……"):
        result = provider.fetch(keyword.strip(), marketplace, timeframe)

    if result is None:
        exc = getattr(provider, "last_error", None)
        st.error("获取失败")
        if exc is not None:
            st.write(f"**错误类型：** `{type(exc).__name__}`")
            st.write(f"**错误信息：** {exc}")
            if "429" in str(exc) or "TooManyRequests" in type(exc).__name__:
                st.warning(
                    "Google Trends 返回了 429 限流响应。请停止重复测试，等待一段时间后再试；"
                    "更换参数或延长超时并不能保证解除限流。"
                )
        else:
            st.write("Provider 未返回数据，也没有保留到具体异常。")
        st.write(f"**查询关键词：** {keyword.strip()}")
        st.write(f"**目标市场：** {MARKETPLACES[marketplace]['label']}")
        st.write(f"**时间范围：** {timeframe}")
        st.caption(
            "此页面使用与原项目相同的 pytrends 调用方式。如果原项目同一时刻仍成功，"
            "请确认原项目是否通过其他启动脚本、代理配置或不同的 pytrends 版本运行。"
        )
        return

    st.success("获取成功")
    data_df = pd.DataFrame(result["data"])
    if data_df.empty:
        st.warning("请求成功，但没有可展示的月度数据。")
        return

    data_df["date"] = data_df["date"].astype(str)
    data_df = data_df.rename(columns={"date": "月份", "value": "兴趣度指数"})
    left, right = st.columns([2, 1])
    with left:
        st.subheader("月度兴趣度趋势")
        fig = px.line(
            data_df,
            x="月份",
            y="兴趣度指数",
            markers=True,
            title=f"{keyword.strip()} · {MARKETPLACES[marketplace]['label']}",
        )
        fig.update_layout(
            yaxis_range=[0, 100], xaxis_title="月份", yaxis_title="兴趣度指数"
        )
        st.plotly_chart(fig, use_container_width=True)

    with right:
        st.subheader("趋势指标")
        direction_map = {"up": "上升 ↑", "down": "下降 ↓", "stable": "相对稳定"}
        st.metric(
            "趋势方向", direction_map.get(result["direction"], result["direction"])
        )
        st.metric("前后半段均值变化", f'{result["growth"]}%')
        st.caption("注意：该增幅是前后半段均值变化，不是严格意义上的同比增长。")
        st.write("**计算公式**")
        st.code(result["formula"])

    st.subheader("峰值月份")
    if result["peak_months"]:
        peaks_df = pd.DataFrame(result["peak_months"])
        peaks_df = peaks_df.rename(
            columns={
                "rank": "排名",
                "month": "月份",
                "year": "年份",
                "label": "日期",
                "value": "兴趣度指数",
            }
        )
        st.dataframe(peaks_df, use_container_width=True, hide_index=True)
    else:
        st.write("数据点不足，无法计算峰值月份。")

    with st.expander("查看计算证据"):
        st.json(result["evidence"])

    csv = data_df.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        "下载月度趋势 CSV",
        data=csv,
        file_name="google_trends_monthly.csv",
        mime="text/csv",
    )
    st.caption(f"数据来源：{result['source']} · 获取时间：{result['data_timestamp']}")


if __name__ == "__main__":
    main()
