"""Tests for the HITSZ (哈尔滨工业大学(深圳)) adapter.

Fixtures are real fetched HTML:
  * ``list_cs.html``        — cs.hitsz.edu.cn/szll1.htm 师资力量 roster (102 cards)
  * ``profile_sample.html`` — homepage.hit.edu.cn/chenkehai (faculty.hitsz redirect)
  * ``profile_sample2.html``— homepage.hit.edu.cn/zhangmeishan
"""

from pathlib import Path

import pytest

from claw.adapters.base import ListItem
from claw.adapters.hitsz import HitszAdapter

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "hitsz"
LIST_URL = "http://cs.hitsz.edu.cn/szll1.htm"


@pytest.fixture
def adapter():
    return HitszAdapter()


# ---------------------------------------------------------------------------
# List page
# ---------------------------------------------------------------------------


def test_parse_list_count(adapter):
    html = (FIX / "list_cs.html").read_text(encoding="utf-8")
    items = adapter.parse_list(html, LIST_URL)
    # Roster carries 102 teacher-cards (96 faculty.hitsz + 5 homepage.hit + 1 info/).
    assert len(items) >= 95, f"expected ~102 teachers, got {len(items)}"


def test_parse_list_names_and_links(adapter):
    html = (FIX / "list_cs.html").read_text(encoding="utf-8")
    items = adapter.parse_list(html, LIST_URL)
    # 100% names + profile links.
    assert all(it.name_cn for it in items)
    assert all(it.profile_url for it in items)
    # Absolutised, real URLs only.
    assert all(it.profile_url.startswith("http") for it in items)


def test_parse_list_no_js_template_leak(adapter):
    """The page's pinyin-index <script> template literal must not leak in."""
    html = (FIX / "list_cs.html").read_text(encoding="utf-8")
    items = adapter.parse_list(html, LIST_URL)
    for it in items:
        assert "value." not in it.name_cn
        assert "+" not in (it.profile_url or "")
        assert "'" not in (it.profile_url or "")


def test_parse_list_titles_and_photos(adapter):
    html = (FIX / "list_cs.html").read_text(encoding="utf-8")
    items = adapter.parse_list(html, LIST_URL)
    with_title = [it for it in items if it.title]
    # Most cards carry a 职称 line (教授/博导, 副教授, 特任研究员, ...).
    assert len(with_title) / len(items) > 0.8
    with_photo = [it for it in items if it.photo_url]
    assert len(with_photo) / len(items) > 0.8


def test_parse_list_known_person(adapter):
    html = (FIX / "list_cs.html").read_text(encoding="utf-8")
    items = adapter.parse_list(html, LIST_URL)
    by_name = {it.name_cn: it for it in items}
    assert "陈科海" in by_name
    assert "faculty.hitsz.edu.cn/chenkehai" in by_name["陈科海"].profile_url
    assert by_name["陈科海"].title and "教授" in by_name["陈科海"].title


# ---------------------------------------------------------------------------
# Profile page (homepage.hit.edu.cn template)
# ---------------------------------------------------------------------------


def test_parse_profile_reversed_email(adapter):
    html = (FIX / "profile_sample.html").read_text(encoding="utf-8")
    item = ListItem(name_cn="陈科海", profile_url="https://homepage.hit.edu.cn/chenkehai")
    p = adapter.parse_profile(html, "https://homepage.hit.edu.cn/chenkehai", item)
    # EmailText stores the address reversed; adapter must un-reverse it.
    assert p.email == "chenkehai@hit.edu.cn"
    assert p.email_obfuscated is True


def test_parse_profile_reversed_email_gmail(adapter):
    """A reversed gmail still matches the email regex *forwards* — guard against
    the adapter trusting the raw (reversed) string."""
    html = (FIX / "profile_sample2.html").read_text(encoding="utf-8")
    item = ListItem(name_cn="张梅山", profile_url="https://homepage.hit.edu.cn/zhangmeishan")
    p = adapter.parse_profile(html, "https://homepage.hit.edu.cn/zhangmeishan", item)
    assert p.email == "mason.zms@gmail.com"
    assert p.email_obfuscated is True


def test_parse_profile_research_clean(adapter):
    html = (FIX / "profile_sample.html").read_text(encoding="utf-8")
    item = ListItem(name_cn="陈科海", profile_url="https://homepage.hit.edu.cn/chenkehai")
    p = adapter.parse_profile(html, "https://homepage.hit.edu.cn/chenkehai", item)
    assert p.research_interests, "expected 研究方向 tags"
    # Tags are clean: bounded length, no brackets / sentence punctuation.
    assert all(2 <= len(t) <= 25 for t in p.research_interests)
    assert all(not any(c in t for c in "。！？()（）") for t in p.research_interests)
    assert "自然语言处理" in p.research_interests


def test_parse_profile_no_js_no_nav(adapter):
    """Whatever we surface as bio/quota must be free of JS and nav leakage."""
    html = (FIX / "profile_sample.html").read_text(encoding="utf-8")
    item = ListItem(name_cn="陈科海", profile_url="https://homepage.hit.edu.cn/chenkehai")
    p = adapter.parse_profile(html, "https://homepage.hit.edu.cn/chenkehai", item)
    # Static profile has no prose bio (it lives on a JS sub-tab) — but if a
    # future fetch yields one, it must never carry JS markers.
    if p.bio_text:
        assert "function" not in p.bio_text
        assert "<script" not in p.bio_text
    if p.raw_quota_text:
        assert "function" not in p.raw_quota_text
        assert "招生招聘" not in p.raw_quota_text


def test_parse_profile_uses_list_item_fallbacks(adapter):
    """When the profile body is empty/unknown, list-item fields survive."""
    item = ListItem(
        name_cn="某老师",
        profile_url="http://cs.hitsz.edu.cn/info/1191/6080.htm",
        title="教授",
        photo_url="http://cs.hitsz.edu.cn/x.png",
    )
    p = adapter.parse_profile("<html><body></body></html>",
                              "http://cs.hitsz.edu.cn/info/1191/6080.htm", item)
    assert p.name_cn == "某老师"
    assert p.title == "教授"
    assert p.photo_url == "http://cs.hitsz.edu.cn/x.png"
    assert p.source_url == "http://cs.hitsz.edu.cn/info/1191/6080.htm"
