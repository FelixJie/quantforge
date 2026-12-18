"""akshare 1.20.x 批量改名兼容层。

服务器 akshare 已升到 1.20.65(1.20.41-48 起批量更名, 旧名访问直接抛 AttributeError),
本地开发机 1.18.48 仍是旧名。各数据源一律用 resolve_ak_fn(旧名) 取接口:
新名优先, 旧名兜底, 两者都不可用返回 None。

改名对照(akshare changelog 1.20.41-1.20.48, 报错文案自带新名):
  stock_zh_a_hist              -> stock_zh_a_hist_em             (1.20.46)
  stock_zh_a_daily             -> stock_zh_a_hist_sina           (1.20.46)
  stock_info_global_cls        -> stock_news_global_cls          (1.20.41)
  stock_info_global_em         -> stock_news_global_em           (1.20.41)
  stock_sector_fund_flow_rank  -> stock_fund_flow_sector_rank_em (1.20.45)
  macro_china_market_margin_sh -> stock_margin_sse_js            (1.20.48)
  macro_china_market_margin_sz -> stock_margin_szse_js           (1.20.48)
  sw_index_first_info          -> index_first_info_sw            (1.20.45)
  tool_trade_date_hist_sina    -> calendar_trade_date_hist_sina  (1.20.45)

已知列差异:
  - index_zh_daily_tx(旧 stock_zh_index_daily_tx): volume=成交量(股)/amount=成交额(元),
    与旧版 amount=成交量(手) 不同 —— 见 home.py:_fetch_mkvol_hist 单独处理。
  - stock_news_global_em 无"内容"列(旧版也只有"摘要"), 读"摘要"。
  - stock_margin_sse_js/szse_js 列与旧 macro_* 完全一致, 但集思录源数据滞后约 2 周。
"""

_RENAMES: dict[str, str] = {
    "stock_zh_a_hist": "stock_zh_a_hist_em",
    "stock_zh_a_daily": "stock_zh_a_hist_sina",
    "stock_info_global_cls": "stock_news_global_cls",
    "stock_info_global_em": "stock_news_global_em",
    "stock_sector_fund_flow_rank": "stock_fund_flow_sector_rank_em",
    "macro_china_market_margin_sh": "stock_margin_sse_js",
    "macro_china_market_margin_sz": "stock_margin_szse_js",
    "sw_index_first_info": "index_first_info_sw",
    "tool_trade_date_hist_sina": "calendar_trade_date_hist_sina",
}


def resolve_ak_fn(name: str):
    """按旧名解析 akshare 接口: 新名优先, 旧名兜底; 都不可用返回 None。

    注意: 新版 akshare 对已更名旧名会返回一个调用即抛 AttributeError 的 shim,
    因此"新名存在"时绝不回退旧名。
    """
    import akshare as ak

    new = _RENAMES.get(name)
    if new:
        fn = getattr(ak, new, None)
        if fn is not None:
            return fn
    return getattr(ak, name, None)
