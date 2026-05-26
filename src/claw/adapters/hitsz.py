"""Harbin Institute of Technology, Shenzhen (哈尔滨工业大学(深圳)) adapter.

v0.5 covers ONE department:

* ``cs`` — 计算机科学与技术学院 (cs.hitsz.edu.cn). The 师资力量 roster
  ``/szll1.htm`` is a *static* CMS page: a grid of
  ``<div class="teacher-card">`` cards, each one::

      <div class="teacher-card">
        <a href="http://faculty.hitsz.edu.cn/<id>" class="card " target="_blank">
          <img class="card-img-top ..." alt="陈科海" src="/__local/.../X.png" />
          <div class="card-body">
            <p class="card-title teacher-name text-center">陈科海</p>
            <p class="card-title text-center teacher-title">教授、博导</p>
          </div>
        </a>
      </div>

  So the list page hands us name + title + photo + profile_url for every
  PI without needing JS. ~102 cards total. Three card flavours:

  - 96 link to ``faculty.hitsz.edu.cn/<id>`` (the central faculty portal,
    which 301-redirects to ``homepage.hit.edu.cn/<id>``);
  - 5 link directly to ``homepage.hit.edu.cn/<id>`` (校本部双聘 PIs);
  - 1 links to an in-site ``info/1191/<id>.htm`` detail article.

  The page also carries a ``var jslb_data = [...]`` JS array (one record
  per teacher) used by a client-side pinyin index toggle, plus an empty
  ``<script>`` template literal (``'+value.detail_url+'``). We parse the
  pre-rendered static ``teacher-card`` DOM and ignore both, so no JS is
  ever executed; the JS template literal is rejected because its "href"
  isn't a real URL and its "name" is a ``'+value.t_name+'`` placeholder.

Profile pages (homepage.hit.edu.cn — the "教师个人主页" platform) DO
serve useful static content in the default tab::

    <h3 class="tit chineseName">陈科海</h3>
    <span class="user-position" title="信息学部/计算机科学与技术学院（深圳）">...</span>
    <span class="user-label" title="自然语言处理,大模型智能体,多模态可信推理">...</span>   ← 研究方向
    <li class="addr"><em>...邮箱</em><div><p class="EmailText">nc.ude.tih@iaheknehc</p></div></li>
    <li class="addr"><em>...地址</em>...深圳市南山区...</li>

Two anti-scrape quirks worth noting:

1. **Reversed email.** ``p.EmailText`` always stores the address with its
   characters reversed (``nc.ude.tih@iaheknehc`` → ``chenkehai@hit.edu.cn``,
   ``moc.liamg@smz.nosam`` → ``mason.zms@gmail.com``). We must reverse the
   raw string before running ``extract_email`` — the reversed form of a
   gmail address still matches the plain email regex, so naively trusting
   the raw text yields garbage. Reversing is deterministic for this
   platform.
2. **No prose bio in the default tab.** The free-text 个人简介 lives on a
   JS-loaded sub-tab, so the static profile gives us only the structured
   fields (name / 研究方向 / email / position / address). ``bio_text`` is
   therefore usually empty — the DeepSeek enrich step (or a Playwright
   sub-tab crawl) fills it in later.

Known limitations
-----------------
1. **faculty.hitsz.edu.cn is JS + slow / VPS-flaky.** ``faculty.hitsz``
   profile URLs 301 to ``homepage.hit.edu.cn``; the redirect target serves
   static structured content but the prose bio still needs JS. The crawl
   pipeline's stealth (Playwright) fetcher handles the redirect + sub-tabs
   on the China box; ``parse_profile`` here works on whatever static HTML
   it receives (homepage.hit.edu.cn template) and degrades gracefully.
2. **homepage.hit.edu.cn 校本部双聘 PIs.** Same template, so the single
   profile parser covers them too.
3. **info/1191 in-site detail page.** One PI (贾小华) uses an in-site
   article URL; it isn't the homepage.hit template, so parse_profile
   returns list-item data verbatim (name + title + photo). Enricher fills
   the rest.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from ..core.parser_utils import (
    absolutize,
    extract_email,
    find_recruit_paragraphs,
    parse,
    text_of,
)
from ..models.pydantic_models import AdvisorPartial
from .base import ListItem, SchoolAdapter, register

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_FACULTY_TITLE_KEYWORDS: tuple[str, ...] = (
    "教授", "副教授", "助理教授", "讲师", "研究员", "副研究员",
    "助理研究员", "工程师", "高级工程师", "实验师", "讲席", "特聘",
    "长聘", "准聘", "博导", "硕导", "院士", "Professor", "Lecturer",
    "Researcher",
)

_NON_FACULTY_HINTS: tuple[str, ...] = (
    "博士后", "博士研究生", "硕士研究生", "在读", "校友",
)

_SPLIT_RE = re.compile(r"[、，,；;/]+")

# Strip the JS placeholder that leaks from the pinyin-index <script> template.
_JS_PLACEHOLDER_RE = re.compile(r"['\"]\s*\+\s*value\.")


def _is_tag(p: str) -> bool:
    return 2 <= len(p) <= 25 and not any(c in p for c in "。！？()（）")


def _split_interests(text: str) -> list[str]:
    out: list[str] = []
    for line in text.split("\n"):
        line = line.strip(" 　。.；;:：")
        if not line:
            continue
        for p in _SPLIT_RE.split(line):
            p = p.strip(" 　。.；;:：等以及和与的")
            if _is_tag(p):
                out.append(p)
        if len(out) >= 15:
            break
    seen: set[str] = set()
    deduped: list[str] = []
    for t in out:
        if t not in seen:
            seen.add(t)
            deduped.append(t)
    return deduped[:10]


def _looks_like_faculty(title: str | None) -> bool:
    if not title:
        return True
    if any(kw in title for kw in _NON_FACULTY_HINTS):
        return False
    return any(kw in title for kw in _FACULTY_TITLE_KEYWORDS) or len(title) <= 12


def _is_real_name(name: str) -> bool:
    """Reject JS template placeholders and obvious noise."""
    if not name:
        return False
    if _JS_PLACEHOLDER_RE.search(name):
        return False
    if "value." in name or name.startswith(("'", '"', "+")):
        return False
    if len(name) > 20:
        return False
    # Require at least one CJK char or ASCII letter.
    return any("一" <= c <= "鿿" or c.isalpha() for c in name)


# Reversed-email guard: homepage.hit EmailText stores the address backwards.
def _deobfuscate_reversed_email(raw: str) -> tuple[str | None, bool]:
    """homepage.hit.edu.cn stores ``p.EmailText`` reversed.

    Reverse the raw string, then run the standard extractor. Returns
    ``(email, was_obfuscated)`` — obfuscated is always True here because the
    plaintext was deliberately scrambled.
    """
    if not raw or "@" not in raw:
        return None, False
    email, _ = extract_email(raw[::-1])
    if email:
        return email, True
    return None, False


# ---------------------------------------------------------------------------
# List parser
# ---------------------------------------------------------------------------


def _parse_list_cs(html: str, list_url: str) -> list[ListItem]:
    """cs.hitsz.edu.cn 师资力量 roster (``/szll1.htm``).

    Walk ``div.teacher-card`` cards. Each card is a single ``<a class="card">``
    wrapping an ``<img alt=name src=photo>`` and a ``.card-body`` with
    ``p.teacher-name`` + ``p.teacher-title``. No email/phone on the list page.
    """
    tree = parse(html)
    items: list[ListItem] = []
    seen: set[str] = set()
    for card in tree.css("div.teacher-card"):
        a = card.css_first("a.card") or card.css_first("a[href]")
        if a is None:
            continue
        href = (a.attributes.get("href") or "").strip()
        if not href:
            continue
        # Reject the JS template literal href ("'+value.detail_url+'").
        if _JS_PLACEHOLDER_RE.search(href) or href.startswith(
            ("#", "javascript:", "mailto:")
        ):
            continue

        name_node = card.css_first("p.teacher-name")
        name = text_of(name_node)
        if not name:
            # Fall back to the <img alt="姓名"> attribute.
            img = card.css_first("img")
            if img is not None:
                name = (img.attributes.get("alt") or "").strip()
        name = name.strip()
        if not _is_real_name(name):
            continue

        title_node = card.css_first("p.teacher-title")
        title = text_of(title_node) or None
        if title and _JS_PLACEHOLDER_RE.search(title):
            title = None
        if not _looks_like_faculty(title):
            continue

        photo: str | None = None
        img = card.css_first("img")
        if img is not None:
            src = (img.attributes.get("src") or "").strip()
            if src and not _JS_PLACEHOLDER_RE.search(src):
                photo = absolutize(list_url, src)

        absurl = absolutize(list_url, href)
        # faculty.hitsz.edu.cn / homepage.hit.edu.cn 的明文 http:// 端口是死的,
        # 直连会挂到超时 (~60s/人); 只有 https:// 响应 (faculty 301→https
        # homepage)。列表页给的 href 多为 http://, 这里强制升级 scheme, 否则
        # 整轮 crawl 会因为每个 profile 卡 ~60s 而拖到超时。
        if absurl.startswith("http://"):
            _host = (urlparse(absurl).hostname or "").lower()
            if _host in ("faculty.hitsz.edu.cn", "homepage.hit.edu.cn"):
                absurl = "https://" + absurl[len("http://") :]
        if absurl in seen:
            continue
        seen.add(absurl)
        items.append(
            ListItem(
                name_cn=name,
                profile_url=absurl,
                title=title,
                photo_url=photo,
            )
        )
    return items


# ---------------------------------------------------------------------------
# Profile parser (homepage.hit.edu.cn 教师个人主页 template)
# ---------------------------------------------------------------------------


def _empty_partial(list_item: ListItem, profile_url: str) -> AdvisorPartial:
    return AdvisorPartial(
        name_cn=list_item.name_cn,
        title=list_item.title,
        email=list_item.email,
        email_obfuscated=False if list_item.email else True,
        phone=list_item.phone,
        photo_url=list_item.photo_url,
        homepage=profile_url,
        source_url=profile_url,
    )


def _parse_profile_homepage(
    html: str, profile_url: str, list_item: ListItem
) -> AdvisorPartial:
    """homepage.hit.edu.cn / faculty.hitsz (post-redirect) profile.

    Static structured fields only (the prose bio is on a JS sub-tab):
      * ``span.user-label[title]``    → 研究方向
      * ``span.user-position[title]`` → 目前就职 (dept/position)
      * ``p.EmailText``               → reversed email
      * ``h3.tit.chineseName``        → name (cross-check)
      * ``img.img-thumbnail[data-src]`` → photo
    """
    tree = parse(html)

    name = list_item.name_cn
    if not name:
        h = tree.css_first("h3.chineseName") or tree.css_first("h3.tit")
        name = text_of(h)
    title = list_item.title
    email = list_item.email
    email_obfuscated = False
    phone = list_item.phone
    photo_url = list_item.photo_url

    # ---- research interests (span.user-label) ----
    research_tags: list[str] = []
    label = tree.css_first("span.user-label")
    if label is not None:
        raw = (label.attributes.get("title") or "").strip() or text_of(label)
        if raw:
            research_tags = _split_interests(raw)

    # ---- email (reversed p.EmailText) ----
    if not email:
        em_node = tree.css_first("p.EmailText")
        if em_node is not None:
            raw_email = text_of(em_node)
            email, email_obfuscated = _deobfuscate_reversed_email(raw_email)

    # ---- photo ----
    if not photo_url:
        img = tree.css_first("img.img-thumbnail")
        if img is not None:
            src = (
                img.attributes.get("data-src")
                or img.attributes.get("src")
                or ""
            ).strip()
            if src and "defult" not in src and "default" not in src:
                photo_url = absolutize(profile_url, src)

    # ---- recruiting signal — scope to the main info container only ----
    content = (
        tree.css_first("div.user-info")
        or tree.css_first("div.teacherInfo")
        or tree.css_first("div.main")
        or tree.body
    )
    scope_text = (
        content.text(separator=" ", strip=True) if content is not None else ""
    )
    recruit_chunks = find_recruit_paragraphs(scope_text) if scope_text else []
    raw_quota_text = "\n\n".join(recruit_chunks[:3]) if recruit_chunks else None

    return AdvisorPartial(
        name_cn=name,
        title=title,
        email=email,
        email_obfuscated=email_obfuscated,
        phone=phone,
        photo_url=photo_url,
        homepage=profile_url,
        bio_text=None,  # prose bio lives on a JS sub-tab; enricher fills it
        research_interests=research_tags,
        raw_quota_text=raw_quota_text,
        is_recruiting=True if recruit_chunks else None,
        source_url=profile_url,
    )


def _has_homepage_markers(html: str) -> bool:
    """Cheap sniff: does this look like the homepage.hit teacher template?"""
    if not html:
        return False
    return "chineseName" in html or "EmailText" in html or "user-label" in html


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


@register
class HitszAdapter(SchoolAdapter):
    school_code = "hitsz"
    supports = {"cs"}

    def parse_list(self, html: str, list_url: str) -> list[ListItem]:
        return _parse_list_cs(html, list_url)

    def parse_profile(
        self, html: str, profile_url: str, list_item: ListItem
    ) -> AdvisorPartial:
        host = (urlparse(profile_url).hostname or "").lower()
        if host.startswith(("homepage.hit", "faculty.hitsz")):
            return _parse_profile_homepage(html, profile_url, list_item)
        # In-site info/ article or unknown host — keep list-item data verbatim.
        # Still try the homepage template in case the redirect already landed
        # us on a homepage.hit body served from a different host alias.
        if _has_homepage_markers(html):
            return _parse_profile_homepage(html, profile_url, list_item)
        return _empty_partial(list_item, profile_url)
