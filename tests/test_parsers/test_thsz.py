"""Tests for the THSZ (清华大学(深圳) SIGS) adapter.

Coverage:
* ``cs`` / ``dii`` list pages are the teacherHome JSON envelope (POST result).
* Profile pages are www.sigs subsites (``/<slug>/main.htm``).
* ``ai`` (ai.sigs.tsinghua.edu.cn) could not be fetched from the VPS / WebFetch
  egress (geo-restricted), so there is no fixture; the static parser is only
  smoke-tested for graceful degradation on empty input.
"""

from pathlib import Path

import pytest

from claw.adapters.base import ListItem
from claw.adapters.thsz import ThszAdapter

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "thsz"

ENDPOINT = "https://www.sigs.tsinghua.edu.cn/_wp3services/generalQuery?queryObj=teacherHome"


@pytest.fixture
def adapter():
    return ThszAdapter()


# ---------------------------------------------------------------------------
# list parsing (JSON envelope)
# ---------------------------------------------------------------------------


def test_parse_list_cs(adapter):
    html = (FIX / "list_cs.json").read_text(encoding="utf-8")
    items = adapter.parse_list(html, ENDPOINT)
    # 计算机科学与技术 discipline: 13 PIs in the captured snapshot.
    assert len(items) == 13
    assert all(it.name_cn for it in items)
    assert all(it.profile_url for it in items)
    with_email = [it for it in items if it.email]
    assert len(with_email) / len(items) >= 0.8
    # profile URLs are absolute SIGS subsites
    assert all(it.profile_url.startswith("http") for it in items)
    assert all("@" in it.email for it in items if it.email)


def test_parse_list_dii(adapter):
    html = (FIX / "list_dii.json").read_text(encoding="utf-8")
    items = adapter.parse_list(html, ENDPOINT)
    # 数据与信息研究院 institute: 69 PIs (superset of cs) in the snapshot.
    assert len(items) >= 60
    assert all(it.name_cn for it in items)
    assert all(it.profile_url for it in items)
    with_email = [it for it in items if it.email]
    assert len(with_email) / len(items) >= 0.8


def test_parse_list_dedupes_by_url(adapter):
    html = (FIX / "list_dii.json").read_text(encoding="utf-8")
    items = adapter.parse_list(html, ENDPOINT)
    urls = [it.profile_url for it in items]
    assert len(urls) == len(set(urls))


def test_parse_list_ignores_landing_shell(adapter):
    # A bare www.sigs landing page (no JSON) has no faculty cards -> [].
    assert adapter.parse_list("<html><body>nav only</body></html>", ENDPOINT) == []


def test_titles_are_faculty_ranks(adapter):
    html = (FIX / "list_cs.json").read_text(encoding="utf-8")
    items = adapter.parse_list(html, ENDPOINT)
    kws = ("教授", "副教授", "助理教授", "研究员", "讲师", "院士")
    titled = [it for it in items if it.title]
    assert titled  # CS rows all carry a 职称
    assert all(any(k in it.title for k in kws) for it in titled)


# ---------------------------------------------------------------------------
# profile parsing (www.sigs subsite)
# ---------------------------------------------------------------------------


def test_parse_profile_jiangyong(adapter):
    html = (FIX / "profile_sample.html").read_text(encoding="utf-8")
    url = "http://www.sigs.tsinghua.edu.cn/jy/main.htm"
    item = ListItem(name_cn="江勇", profile_url=url, title="教授")
    p = adapter.parse_profile(html, url, item)
    assert p.name_cn == "江勇"
    assert p.email == "jiangy@sz.tsinghua.edu.cn"
    assert p.research_interests  # research prose is parseable
    assert all(len(t) <= 25 and "(" not in t and "（" not in t for t in p.research_interests)
    assert p.bio_text and "function" not in p.bio_text and "<script" not in p.bio_text


def test_parse_profile_recovers_email_when_listitem_empty(adapter):
    # Even with an empty list_item, the head card yields name + email + phone.
    html = (FIX / "profile_sample.html").read_text(encoding="utf-8")
    url = "http://www.sigs.tsinghua.edu.cn/jy/main.htm"
    p = adapter.parse_profile(html, url, ListItem(name_cn="", profile_url=url))
    assert p.name_cn == "江勇"
    assert p.email == "jiangy@sz.tsinghua.edu.cn"
    assert p.phone and "26036758" in p.phone


def test_parse_profile_no_js_no_nav(adapter):
    for fx in ("profile_sample.html", "profile_sample2.html"):
        html = (FIX / fx).read_text(encoding="utf-8")
        url = "http://www.sigs.tsinghua.edu.cn/x/main.htm"
        p = adapter.parse_profile(html, url, ListItem(name_cn="测试", profile_url=url))
        assert p.bio_text or p.research_interests
        if p.bio_text:
            assert "function" not in p.bio_text
            assert "var " not in p.bio_text
        # recruit text must never be polluted by global nav keywords
        assert "招生招聘" not in (p.raw_quota_text or "")
        if p.research_interests:
            assert all(
                len(t) <= 25 and "(" not in t and "（" not in t
                for t in p.research_interests
            )


def test_parse_profile_has_research_or_bio(adapter):
    html = (FIX / "profile_sample2.html").read_text(encoding="utf-8")
    url = "http://www.sigs.tsinghua.edu.cn/xst/main.htm"
    item = ListItem(name_cn="夏树涛", profile_url=url, title="教授")
    p = adapter.parse_profile(html, url, item)
    assert p.bio_text or p.research_interests
    assert p.email == "xiast@sz.tsinghua.edu.cn"


# ---------------------------------------------------------------------------
# ai dept — JS-only host, no fixture; smoke test graceful degradation
# ---------------------------------------------------------------------------


def test_ai_list_empty_html_degrades(adapter):
    # ai.sigs is JS / unreachable from the VPS; an empty/SPA shell -> [].
    items = adapter.parse_list(
        "<html><body></body></html>", "https://ai.sigs.tsinghua.edu.cn/faculty"
    )
    assert items == []


def test_ai_list_parses_static_anchors(adapter):
    # If the China-box fetch returns static /faculty/info/N anchors, parse them.
    html = """
    <html><body>
      <div class="list">
        <a href="/faculty/info/10"><img src="/a.jpg" alt="x">金欣</a>
        <a href="/faculty/info/18">王兴军</a>
        <a href="/about">关于</a>
      </div>
    </body></html>
    """
    items = adapter.parse_list(html, "https://ai.sigs.tsinghua.edu.cn/faculty")
    names = {it.name_cn for it in items}
    assert names == {"金欣", "王兴军"}
    assert all(it.profile_url.startswith("https://ai.sigs.tsinghua.edu.cn/faculty/info/") for it in items)


def test_ai_profile_degrades_on_empty(adapter):
    url = "https://ai.sigs.tsinghua.edu.cn/faculty/info/10"
    item = ListItem(name_cn="金欣", profile_url=url, title="教授", email="x@sz.tsinghua.edu.cn")
    p = adapter.parse_profile("<html><body></body></html>", url, item)
    # falls back to list-item fields without raising
    assert p.name_cn == "金欣"
    assert p.email == "x@sz.tsinghua.edu.cn"
    assert p.source_url == url
