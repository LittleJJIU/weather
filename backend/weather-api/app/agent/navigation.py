"""Resolve the model's navigation intent against the menu used by the Vue app."""
import json
import logging
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from pydantic import constr

from .schemas import StrictModel


PAGE_TOOL = "show_traffic_page"
CATALOG = Path(os.environ.get("TRAFFIC_NAVIGATION_FILE") or
               Path(__file__).resolve().parents[4] / "frontend/src/navigation.json")


class PageArgs(StrictModel):
    page: constr(strict=True, strip_whitespace=True, min_length=1, max_length=200)


def _key(text):
    return re.sub(r"[\s→/＞>·\-【】「」“”]+", "", unicodedata.normalize("NFKC", text).casefold())


@dataclass(frozen=True)
class Page:
    label: str
    parent: str
    detail: str
    features: tuple

    @property
    def breadcrumb(self):
        return f"{self.parent} → {self.label}" if self.parent else self.label

    @property
    def guide(self):
        if self.parent == "系统设置":
            start = f"点击页面右上角的齿轮图标，进入“{self.breadcrumb}”。"
        elif self.parent == "数据中心":
            start = f"点击顶部导航栏的“数据中心”，再选择“{self.label}”标签。"
        else:
            start = f"打开“{self.breadcrumb}”。"
        return start + ("\n\n" + self.detail if self.detail else "")


def load_pages(path):
    try:
        menu = json.loads(path.read_text(encoding="utf-8"))
        pages = {}
        for group, parent in (("main", ""), ("dataTabs", "数据中心"), ("settingsTabs", "系统设置"), ("pages", "")):
            for row in menu[group]:
                label = row["label"]
                if label in pages:
                    raise ValueError("duplicate navigation label")
                pages[label] = Page(label, row.get("parent", parent), row.get("detail", ""),
                                    tuple(row.get("features", ())))
        return pages
    except (OSError, KeyError, ValueError, TypeError):
        logging.getLogger(__name__).warning("Traffic navigation catalog unavailable")
        return {}


PAGES = load_pages(CATALOG)
PAGE_DESCRIPTION = (
    "仅用于询问入口或操作方法。page 填用户想找的页面或功能，结合上文理解指代。"
    "换话题时优先本轮，未知功能照抄，切勿强选。查数据请用业务查询。页面及相关操作："
    + "；".join(p.breadcrumb + ("（" + "、".join(p.features) + "）" if p.features else "")
               for p in PAGES.values())
)


def _matches(text, *, explicit=False):
    key = _key(text)
    if not key:
        return []
    exact, hits = [], []
    for page in PAGES.values():
        names = [_key(name) for name in (page.label, page.breadcrumb, *page.features)]
        if key in names:
            exact.append(page)
        elif any(name in key for name in names):
            hits.append(page)
    if exact:
        return exact
    # A full breadcrumb identifies the leaf, not each of its ancestors.
    if hits:
        leaves = [p for p in hits if not any(p.label in other.parent for other in hits)]
        scoped = [p for p in leaves if p.parent and any(_key(part) in key for part in p.parent.split(" → "))]
        return scoped or leaves
    if not explicit and len(key) >= 2:
        return [p for p in PAGES.values() if key in _key(p.label)]
    return []


def navigation_arguments(arguments, question):
    """Only normalize the display-only operation. Never repair business query arguments here."""
    try:
        page = PageArgs.parse_raw(arguments).page
    except (ValueError, TypeError):
        page = question.strip()[:200] or "未说明目标"
    # A named control in the current question takes priority over a stale model guess.
    explicit = _matches(question, explicit=True)
    proposed = _matches(page)
    if len(explicit) == 1 and explicit[0].parent and not any(
            p.parent.startswith(explicit[0].breadcrumb) for p in proposed):
        page = explicit[0].breadcrumb
    elif len(explicit) > 1:
        # Shared terms such as alert history span several areas of the product.
        shared = set.intersection(*[{_key(p.label), *map(_key, p.features)} for p in explicit])
        if any(term in _key(question) for term in shared):
            page = question[:200]
    return json.dumps({"page": page}, ensure_ascii=False)


def page_guide(args, context):
    return resolve_page(args.page)


def resolve_page(text):
    choices = _matches(text)
    if len(choices) == 1:
        page = choices[0]
        return {"guide": page.guide, "pages": [page.label]}
    if choices:
        options = "、".join(f"“{p.breadcrumb}”" for p in choices[:4])
        return {"guide": f"有几个相关入口。你想查看{options}中的哪一个？",
                "pages": [p.label for p in choices[:4]]}
    return {"guide": "我还没找到对应的页面。你想完成什么操作？也可以告诉我当前页面上看到的菜单名称。",
            "pages": []}
