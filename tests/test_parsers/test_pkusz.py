"""Tests for the PKU Shenzhen (信息工程学院 / ECE) adapter."""

from pathlib import Path

import pytest

from claw.adapters.base import ListItem
from claw.adapters.pkusz import PkuszAdapter

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "pkusz"

# (fixture file, list_url) for the 4 paginated CS list pages.
LIST_PAGES = [
    ("list_cs.html", "https://www.ece.pku.edu.cn/szdw/js1/jsjyyjs.htm"),
    ("list_cs_p2.html", "https://www.ece.pku.edu.cn/szdw/js1/jsjyyjs/3.htm"),
    ("list_cs_p3.html", "https://www.ece.pku.edu.cn/szdw/js1/jsjyyjs/2.htm"),
    ("list_cs_p4.html", "https://www.ece.pku.edu.cn/szdw/js1/jsjyyjs/1.htm"),
]


@pytest.fixture
def adapter():
    return PkuszAdapter()


def _all_items(adapter):
    items = []
    for fname, url in LIST_PAGES:
        html = (FIX / fname).read_text(encoding="utf-8")
        items += adapter.parse_list(html, url)
    return items


def test_parse_list_first_page(adapter):
    html = (FIX / "list_cs.html").read_text(encoding="utf-8")
    items = adapter.parse_list(html, "https://www.ece.pku.edu.cn/szdw/js1/jsjyyjs.htm")
    # page 1 carries 6 faculty cards
    assert len(items) == 6
    assert all(it.name_cn and it.profile_url for it in items)


def test_parse_list_total_count(adapter):
    items = _all_items(adapter)
    # 6 + 6 + 6 + 2 = 20 PIs across the 4 CS pages
    assert len(items) == 20
    assert all(it.name_cn for it in items)  # names 100% non-empty
    assert all(it.profile_url for it in items)


def test_parse_list_email_coverage(adapter):
    items = _all_items(adapter)
    with_email = [it for it in items if it.email]
    # 19/20 cards expose an email (one PI omits it on the list card)
    assert len(with_email) / len(items) >= 0.8
    # all extracted emails are well-formed (deobfuscation worked)
    for it in with_email:
        assert "@" in it.email and " " not in it.email
        assert it.email == it.email.lower()


def test_parse_list_filters_navigation(adapter):
    """No nav/pagination <li> should leak in as a fake teacher."""
    items = _all_items(adapter)
    names = {it.name_cn for it in items}
    for junk in ("首页", "下页", "尾页", "更多", "上页", "教师", "兼职教师"):
        assert junk not in names


def test_parse_profile_no_js_no_nav(adapter):
    html = (FIX / "profile_sample.html").read_text(encoding="utf-8")
    item = ListItem(
        name_cn="白志强",
        profile_url="https://www.ece.pku.edu.cn/info/1046/2141.htm",
        title="教授",
        email="baizq@pkusz.edu.cn",
    )
    p = adapter.parse_profile(html, item.profile_url, item)
    assert p.bio_text
    assert "function" not in p.bio_text
    assert "<script" not in p.bio_text
    # no footer / nav leakage in bio or quota text
    for tok in ("友情链接", "联系我们", "学院首页", "微 信"):
        assert tok not in (p.bio_text or "")
        assert tok not in (p.raw_quota_text or "")
    if p.research_interests:
        assert all(
            len(t) <= 25 and "(" not in t and "（" not in t
            for t in p.research_interests
        )


def test_parse_profile_has_research_or_bio(adapter):
    for fname, name, url in [
        ("profile_sample.html", "白志强", "https://www.ece.pku.edu.cn/info/1046/2141.htm"),
        ("profile_gaowen.html", "高文", "https://www.ece.pku.edu.cn/info/1046/2153.htm"),
    ]:
        html = (FIX / fname).read_text(encoding="utf-8")
        item = ListItem(name_cn=name, profile_url=url, title="教授")
        p = adapter.parse_profile(html, url, item)
        assert p.bio_text or p.research_interests
        assert p.source_url == url


def test_parse_profile_external_homepage(adapter):
    """高文's profile links to an external personal homepage; the adapter
    should surface it as ``homepage`` instead of the profile URL."""
    html = (FIX / "profile_gaowen.html").read_text(encoding="utf-8")
    url = "https://www.ece.pku.edu.cn/info/1046/2153.htm"
    item = ListItem(name_cn="高文", profile_url=url, title="教授", email="wgao@pku.edu.cn")
    p = adapter.parse_profile(html, url, item)
    assert p.homepage and p.homepage.startswith("http")
    assert "ece.pku.edu.cn" not in p.homepage
