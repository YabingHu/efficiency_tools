"""Conservative checks on the short text promoted to the front page."""
import re
import unicodedata

from .models import NewsItem

NUMBER = re.compile(
    r"\$?\d+(?:\.\d+)*(?:\s*(?:%|×|倍|美元|元|万|亿|gb|mb|tb|ms|毫秒|小时|分钟|秒|"
    r"hours?\b|minutes?\b|seconds?\b|x\b|b\b))?", re.I,
)
QUOTE = re.compile(r'[“「"]([^”」"\n]{2,})[”」"]')


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"(?<=\d),(?=\d{3}\b)", "", " ".join(text.split()))


def _numbers(text: str) -> set[str]:
    result = set()
    for token in NUMBER.findall(text):
        token = token.replace(" ", "").replace("倍", "x").replace("×", "x").replace("毫秒", "ms")
        if token.endswith("美元"):
            token = "$" + token[:-2]
        for unit, suffix in (("hours?", "小时"), ("minutes?", "分钟"), ("seconds?", "秒")):
            token = re.sub(unit + "$", suffix, token)
        result.add(token)
    return result


def unsupported_claim(item: NewsItem, brief: str) -> str | None:
    original = _normalize(f"{item.title} {item.text}")
    lead = _normalize(f"{item.meta.get('headline_zh') or item.title} {brief}")
    if _numbers(lead) - _numbers(original):
        return "数字或单位未在原文匹配"
    if any(quote not in original for quote in QUOTE.findall(lead)):
        return "引语未在原文匹配"
    if (re.search(r"已全面开放|已正式上线|已正式发布|已正式商用", lead)
            and re.search(r"尚未|计划于|即将|coming soon|not yet|will launch", original)
            and not re.search(r"现已上线|已正式发布|已正式商用|is now available",
                              original)):
        return "原文含计划或预告，发布状态待确认"
    return None
