"""飞书 OCR 截图界面杂质清理 + 多图重复内容去重的单元测试。

「分享」截图（如震哥同花顺分享）自带 app 水印行（同花顺10:08）、界面按钮
（Aa）、防伪乱码（55A74/5A 574），且常把同一张截图重发两张导致正文整段
重复（2026-11-10 实测）。_ocr_bytes_sync 出口统一 strip，ocr_message_media
拼接前按规范化相似度去重。
"""

import json

from quantforge.data.feed import feishu as _fs
from quantforge.data.feed import feishu_ocr as _ocr

# 2026-11-10 实测样本：一条消息两张几乎相同的截图（震哥重发）
_BODY = [
    "刚华策是18年左右到现在",
    "新高，不是15年。",
    "如果没有的话，就拿着浙",
    "文做趋势就行。浙文趋势",
    "多走两天后面就不会轻易",
    "被异动压制。昨天尾盘抢",
    "那么多，今天能承接住继",
    "续震荡向上，板块也回流",
    "了，走势就都符合预期。",
]
_BLOCK1 = "\n".join(["同花顺10:08", "55A74", "Aa"] + _BODY)
_BLOCK2 = "\n".join(["同花顺10:08", "5A 574", "Aa"] + _BODY)


# ── _strip_chrome：水印/按钮/防伪乱码整行删除 ────────────────────────────────

def test_strip_chrome_real_sample():
    assert _ocr._strip_chrome(_BLOCK1) == "\n".join(_BODY)
    assert _ocr._strip_chrome(_BLOCK2) == "\n".join(_BODY)


def test_strip_chrome_keeps_real_content():
    text = "\n".join([
        "600519 涨停",           # 纯数字+中文，保留
        "DIF:1.23",              # 带冒号的指标行，保留
        "MACD",                  # 纯字母，保留
        "A50指数",               # 含中文，保留
        "5G通信",                # 含中文，保留
        "同花顺 09:30",           # app 水印（带空格/全角冒号变体）
        "东方财富10：08",         # 全角冒号水印
        "Aa",
    ])
    assert _ocr._strip_chrome(text) == \
        "600519 涨停\nDIF:1.23\nMACD\nA50指数\n5G通信"


def test_is_chrome_line_jumble_variants():
    assert _ocr._is_chrome_line("55A74")
    assert _ocr._is_chrome_line("5A 574")
    assert _ocr._is_chrome_line("IC2503")      # 字母数字混杂防伪/代码形乱串
    assert not _ocr._is_chrome_line("600519")  # 纯数字股票代码保留
    assert not _ocr._is_chrome_line("A50")     # 短于 5 保留
    assert not _ocr._is_chrome_line("浙江建投")


# ── _dedup_similar：重发截图只留一份 ─────────────────────────────────────────

def test_dedup_similar_repost_keeps_first():
    out = _ocr._dedup_similar([_BLOCK1, _BLOCK2])
    assert out == [_BLOCK1]


def test_dedup_similar_keeps_different_content():
    a = "早盘浙文互联承接良好，继续持有"
    b = "下午创业板跳水，注意风险"
    assert _ocr._dedup_similar([a, b]) == [a, b]


def test_dedup_similar_skips_empty_text():
    # 纯空白文本（杂质清理后的空图）不进结果
    assert _ocr._dedup_similar(["正文内容", "  "]) == ["正文内容"]


# ── _ocr_bytes_sync 出口统一 strip（fake 引擎，不加载真 RapidOCR）────────────

def test_ocr_bytes_sync_strips_chrome(monkeypatch):
    class FakeEng:
        def __call__(self, img_bytes):
            return [[0, "同花顺10:08", 0.98], [1, "Aa", 0.97],
                    [2, "600519 涨停", 0.95], [3, "55A74", 0.61]], None

    monkeypatch.setattr(_ocr, "_get_ocr", lambda: FakeEng())
    assert _ocr._ocr_bytes_sync(b"fake") == "600519 涨停"


# ── ocr_message_media：多图重发只拼一份 ──────────────────────────────────────

async def test_ocr_message_media_dedup_repost(monkeypatch):
    monkeypatch.setattr(_fs, "download_message_resource",
                        lambda *a, **k: b"img")
    seen = {"n": 0}

    async def fake_ocr(b64):
        # 模拟 strip 后的两图文字：正文一致，仅一处 OCR 识别差异（15年/16年）
        seen["n"] += 1
        if seen["n"] == 1:
            return "\n".join(_BODY)
        return "\n".join(_BODY).replace("15年", "16年")

    monkeypatch.setattr(_ocr, "ocr_image_bytes", fake_ocr)
    # post 类型带两张图（elements 两组），模拟重发两张相同截图
    msg = {"message_id": "m1", "msg_type": "post",
           "content_raw": json.dumps(
               {"title": "t", "elements": [[{"tag": "img", "image_key": "k1"}],
                                           [{"tag": "img", "image_key": "k2"}]]})}
    text, used = await _ocr.ocr_message_media("uat", msg)
    assert used == 2                                    # 两图都消耗帧数
    assert text == "\n".join(_BODY)                     # 正文只出现一次
