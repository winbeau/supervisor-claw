"""Peking University Shenzhen Graduate School — 信息工程学院 (ECE) adapter.

v1 covers ``cs`` (信息工程学院 计算机/AI 方向). The CS/AI faculty live in the
School of Electronic and Computer Engineering at ``www.ece.pku.edu.cn``.

Site shape
----------
* Faculty roster is split by specialty under ``szdw/js1/``:
    - ``jcdlkxygc.htm``  集成电路科学与工程 (microelectronics — NOT CS/AI)
    - ``jsjyyjs.htm``    计算机科学与技术 (computer science — our scope)
    - ``txyxxxt.htm``    通信与信息系统 (communications — NOT CS/AI)
  We only crawl the 计算机科学与技术 list (``jsjyyjs``) for tight CS/AI scope.
* The 计算机科学与技术 list paginates VSB-style (reverse numbering):
    page 1 = ``szdw/js1/jsjyyjs.htm``
    page 2 = ``szdw/js1/jsjyyjs/3.htm``
    page 3 = ``szdw/js1/jsjyyjs/2.htm``
    page 4 = ``szdw/js1/jsjyyjs/1.htm`` (= 尾页)
  4 pages, 20 PIs total. Each pagination URL is enumerated in schools.yaml;
  the adapter does NOT follow pagination itself.

List card structure (one ``<li aos="fade-up">`` per teacher)::

    <li aos="fade-up">
      <a href="../../info/1046/2141.htm" title="姓名">
        <div class="img_box"> ... <img src="/__local/.../face.jpg"> </div>
        <div class="con">
          <h5>姓名</h5>
          <p><font>职 称：</font>教授</p>
          <p><font>电 话：</font>0755-...</p>
          <p><font>办公室：</font>...</p>
          <p><font>Email：</font>baizq@pkusz.edu.cn</p>
          <p><font>实验室网站：</font>...</p>
          <p><font>研究方向：</font>...</p>
          <h4>更多 +</h4>
        </div>
      </a>
    </li>

Notes
-----
1. Emails on the list card are mostly plaintext but some are obfuscated with
   ``at`` / ``dot`` / ``[at]`` variants (``cy[at]pku dot edu dot cn``).
   ``extract_email`` recovers those natively; we set ``email_obfuscated`` when
   the value held an obfuscated form. A couple of cards carry two addresses
   (``cy[at]... ; ycc929[at]MIT...``) — we keep the first.
2. Page-1 hrefs are ``../../info/...`` (relative to ``szdw/js1/``); deeper pages
   use ``../../../info/...``. ``absolutize`` (urljoin) resolves both correctly.
3. One PI (邹月娴) links to an external lab homepage
   (``https://web.pkusz.edu.cn/adsp/``) instead of an ``info/`` profile; we keep
   that absolute URL and parse_profile best-efforts it (likely no clean bio).
4. Profile pages put body content in ``div#vsb_content_2`` (class ``ar_article``).
   The layout is free-form prose, not labelled ``<h4>`` sections: an ``<h3>``
   heading followed by ``<p>`` paragraphs. Research direction shows up inline as
   ``研究方向：...`` / ``主要研究方向：...``; the bio is the narrative ``<p>``.
   Profiles carry NO email/photo — those come from the list card.
"""

from __future__ import annotations

import re

from ..core.parser_utils import (
    absolutize,
    extract_email,
    find_recruit_paragraphs,
    parse,
    text_of,
)
from ..models.pydantic_models import AdvisorPartial
from .base import ListItem, SchoolAdapter, register

# Title keywords used to keep faculty-like entries and reject obvious
# students / staff. Broad whitelist; ECE titles are inconsistent (e.g.
# 陈语谦's "职称" is actually a role string "AI for Science (AI4S)主任").
_FACULTY_TITLE_KEYWORDS: tuple[str, ...] = (
    "教授", "副教授", "助理教授", "讲师", "研究员", "副研究员",
    "助理研究员", "工程师", "高级工程师", "讲席", "特聘", "长聘",
    "院士", "主任", "Professor", "Lecturer", "Researcher", "Fellow",
)

# Inline research-direction labels found in profile prose / list cards.
_RESEARCH_LABELS = ("主要研究方向", "研究方向", "研究兴趣", "研究领域")

_SPLIT_RE = re.compile(r"[、，,；;/]+")


def _is_tag(p: str) -> bool:
    return 2 <= len(p) <= 25 and not any(c in p for c in "。！？()（）")


def _split_interests(text: str) -> list[str]:
    """Split a research-direction blob into tags.

    Always split on separators line by line. ECE writes things like
    ``1、数据科学与智能计算； 2、大数据应用云平台建设。`` — we strip leading
    enumeration markers (``1、`` ``2.``) before tagging.
    """
    out: list[str] = []
    for line in text.split("\n"):
        line = line.strip(" 。.；;:：")
        if not line:
            continue
        for p in _SPLIT_RE.split(line):
            p = p.strip(" 。.；;:：")
            # strip a leading enumeration marker like "1、" / "2." / "3)"
            p = re.sub(r"^\s*\d+\s*[、.．)）]\s*", "", p).strip()
            if _is_tag(p):
                out.append(p)
        if len(out) >= 12:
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
        # Keep entries without a title rather than silently dropping people;
        # the ECE CS list is small and curated.
        return True
    return any(kw in title for kw in _FACULTY_TITLE_KEYWORDS)


def _field_value(card, label_prefix: str) -> str | None:
    """Read ``<p><font>label：</font>VALUE</p>`` fields.

    ECE wraps each metadata line as ``<p><font>职 称：</font>教授</p>``. We find
    the <p> whose <font> label (whitespace-insensitive) starts with
    ``label_prefix`` and return the text after the colon.
    """
    target = label_prefix.replace(" ", "")
    for p in card.css("p"):
        font = p.css_first("font")
        if font is None:
            continue
        flabel = text_of(font).replace(" ", "").rstrip("：:")
        if flabel.startswith(target):
            full = text_of(p)
            # text_of joins font label + value; cut on the colon.
            if "：" in full:
                return full.split("：", 1)[-1].strip() or None
            if ":" in full:
                return full.split(":", 1)[-1].strip() or None
            return None
    return None


@register
class PkuszAdapter(SchoolAdapter):
    school_code = "pkusz"
    supports = {"cs"}

    # ------------------------------------------------------------------ list
    def parse_list(self, html: str, list_url: str) -> list[ListItem]:
        tree = parse(html)
        items: list[ListItem] = []
        seen_urls: set[str] = set()
        seen_names: set[str] = set()
        for li in tree.css("li"):
            # Only the faculty cards carry an <h5> name node + an <a> wrapper.
            a = li.css_first("a")
            name_node = li.css_first("h5")
            if a is None or name_node is None:
                continue
            name = text_of(name_node)
            if not name:
                continue
            # Must contain CJK (reject menu / pagination <li>s that slipped in).
            if not any("一" <= c <= "鿿" for c in name):
                continue
            href = (a.attributes.get("href") or "").strip()
            if not href:
                continue

            title = _field_value(li, "职称")
            if not _looks_like_faculty(title):
                continue

            email_raw = _field_value(li, "Email") or _field_value(li, "邮箱")
            email, email_obf = (None, False)
            if email_raw:
                email, email_obf = extract_email(email_raw)
            phone = _field_value(li, "电话")

            # Face photo = first <img> inside the card's image box.
            img = li.css_first("div.img_box img") or li.css_first("img")
            photo = img.attributes.get("src") if img is not None else None

            absurl = absolutize(list_url, href)
            if absurl in seen_urls:
                continue
            seen_urls.add(absurl)
            if name in seen_names:
                continue
            seen_names.add(name)

            it = ListItem(
                name_cn=name,
                profile_url=absurl,
                title=title,
                email=email,
                phone=phone,
                photo_url=absolutize(list_url, photo) if photo else None,
            )
            # stash obfuscation flag for parse_profile via a sentinel attr
            it._email_obfuscated = email_obf  # type: ignore[attr-defined]
            items.append(it)
        return items

    # --------------------------------------------------------------- profile
    def parse_profile(
        self, html: str, profile_url: str, list_item: ListItem
    ) -> AdvisorPartial:
        tree = parse(html)
        content = tree.css_first("div#vsb_content_2")
        if content is None:
            # try the more generic vsb_content id, then fall back to body
            for node in tree.css("div"):
                nid = node.attributes.get("id") or ""
                if nid.startswith("vsb_content"):
                    content = node
                    break
        if content is None:
            content = tree.body

        # Collect paragraph + heading text in document order.
        paras: list[str] = []
        if content is not None:
            for n in content.traverse(include_text=False):
                if n.tag in ("p", "h3", "h2", "h4"):
                    t = (n.text(strip=True) or "").strip()
                    # drop the bare "研究方向" heading / repeats; keep prose
                    if t:
                        paras.append(t)

        # Research interests: find a paragraph that carries an inline
        # research-direction label and split its value.
        research_tags: list[str] = []
        for t in paras:
            norm = t.replace(" ", "")
            for label in _RESEARCH_LABELS:
                if norm.startswith(label):
                    val = re.sub(rf"^{label}\s*[:：]?\s*", "", norm)
                    research_tags = _split_interests(val)
                    break
            if research_tags:
                break

        # Bio: the longest narrative paragraph that isn't a bare label / link.
        bio: str | None = None
        best = ""
        for t in paras:
            norm = t.rstrip("：:").replace(" ", "")
            if norm in _RESEARCH_LABELS or norm in (
                "导师与研究领域、方向", "研究方向", "个人简介", "简介",
            ):
                continue
            # skip lines that are mostly a URL / "详情请见个人主页"
            if "http" in t and len(t) < 60:
                continue
            if len(t) > len(best):
                best = t
        if best and len(best) >= 15:
            bio = best[:1000]

        # Recruit signal — scan only the main content, never the nav/footer.
        scope_text = (
            content.text(separator=" ", strip=True) if content is not None else ""
        )
        recruit_chunks = find_recruit_paragraphs(scope_text)
        raw_quota_text = "\n\n".join(recruit_chunks[:3]) if recruit_chunks else None
        is_recruiting = True if recruit_chunks else None

        # Email — prefer the list card value; fall back to profile body text.
        email = list_item.email
        email_obf = bool(getattr(list_item, "_email_obfuscated", False))
        if not email:
            email, email_obf = extract_email(scope_text)

        # Optional external homepage ("详情请见个人主页：<a>...")
        homepage = profile_url
        if content is not None:
            for a in content.css("a"):
                href = (a.attributes.get("href") or "").strip()
                if href.startswith("http") and "ece.pku.edu.cn" not in href:
                    homepage = href
                    break

        return AdvisorPartial(
            name_cn=list_item.name_cn,
            title=list_item.title,
            email=email,
            email_obfuscated=email_obf,
            phone=list_item.phone,
            photo_url=list_item.photo_url,
            homepage=homepage,
            bio_text=bio,
            research_interests=research_tags,
            raw_quota_text=raw_quota_text,
            is_recruiting=is_recruiting,
            source_url=profile_url,
        )
