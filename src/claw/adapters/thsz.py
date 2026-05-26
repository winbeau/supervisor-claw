"""Tsinghua Shenzhen International Graduate School (SIGS, 清华大学(深圳)) adapter.

SIGS organises faculty by *research institute* rather than classic departments.
We cover the CS/AI core as three logical departments declared in
``schools.yaml``:

* ``cs``  — 计算机科学与技术 (discipline). Sourced from the school-wide faculty
  directory filtered to ``exField5 = 计算机科学与技术`` (~13 PIs).
* ``dii`` — 数据与信息研究院 (institute). Same directory filtered to
  ``exField4 like %数据与信息研究院%`` (~69 PIs; a superset of ``cs``).
* ``ai``  — 人工智能硕士项目师资 (the standalone AI master programme site at
  ``ai.sigs.tsinghua.edu.cn``).

Two completely different site backends are involved
---------------------------------------------------
1. **www.sigs.tsinghua.edu.cn — Sudy-CMS teacher-search SPA.** The per-discipline
   pages (``/4984/list.htm`` 计算机科学与技术, ``/sjyxxyjy/list.htm`` 数据与信息
   研究院) are *navigation landing pages only* — they carry zero faculty cards.
   The real faculty directory is ``/7644/list.htm`` (师资队伍) whose grid is
   populated client-side by ``teacher_search.js`` via a POST to
   ``/_wp3services/generalQuery?queryObj=teacherHome`` (``siteId=3``). This is the
   exact same JSON envelope used by the Fudan-cs and ShanghaiTech adapters.

   ``schools.yaml`` therefore declares the ``cs`` / ``dii`` list_urls as POST
   requests against that endpoint with ``conditions`` that scope each
   department server-side. The runner feeds us the JSON body; :meth:`parse_list`
   sniffs the JSON envelope and parses ``data[]`` directly.

   Relevant JSON fields (per ``teacher_search.js`` ``getReturnInfos``):

       title      -> the teacher's *name* (CMS overloads "title" as the name)
       cnUrl      -> absolute profile URL (``/<slug>/main.htm``)
       headerPic  -> photo (site-relative)
       email      -> plaintext, ~100% coverage on CS, ~97% on DII
       phone      -> office phone
       exField1   -> 职称 (教授/副教授/助理教授/研究员/...)
       exField4   -> 研究院/学部 (institute, comma-joined)
       exField5   -> 学科 (discipline, e.g. 计算机科学与技术)
       exField8   -> 导师类型 (博士生导师/硕士生导师)

2. **ai.sigs.tsinghua.edu.cn — standalone AI-programme site (JS).** Profile URLs
   are ``/faculty/info/<int>`` (sequential ids). This host does **not** resolve
   from the VPS / WebFetch egress (geo-restricted), so we could not capture a
   live fixture. :meth:`parse_list` ships a best-effort static parser for the
   ``/faculty`` roster (anchors to ``/faculty/info/N``); if the page turns out to
   be a pure client-rendered SPA it returns ``[]`` and the dept needs a
   Playwright/China-box fetch in a later pass.

Profile pages (www.sigs subsites, ``/<slug>/main.htm``)
-------------------------------------------------------
The head card ``div.news_info`` carries ``姓名职称，导师类型  电话：…  邮箱：…
地址：…`` inline; the page ``<h1>`` is the bare name. The body is a stack of
``div.post.mbox`` section blocks, each ``<div class="tt"><h3 class="tit">
<span class="title">LABEL</span></h3></div><div class="con">…body…</div>``.
Section labels seen: 概况 / 教育经历 / 工作经历 / 学术兼职 / 社会兼职 /
教学课程 / 研究生指导 / 研究领域 / 主要项目 / 代表性论文 / 代表性著作 /
主要专利成果 / 其他成果 / 荣誉奖项. Blocks are emitted twice (sidebar mirror +
main); we keep the first occurrence of each label.

研究领域 is free prose ("主要从事 X、Y、Z 等领域的研究工作" / "研究兴趣为 …"),
not a clean tag list, so we recover tags by regex over that prose and fall back
to the directory ``exField5`` discipline tag.
"""

from __future__ import annotations

import json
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

# ---------------------------------------------------------------------------
# shared helpers
# ---------------------------------------------------------------------------

_FACULTY_TITLE_KEYWORDS: tuple[str, ...] = (
    "教授", "副教授", "助理教授", "讲师",
    "研究员", "副研究员", "助理研究员",
    "讲席", "特聘", "院士",
    "Professor", "Lecturer", "Researcher",
)

# Names in the directory occasionally carry a rank suffix (尤政院士 / 郑泉水院士).
# Strip a trailing 院士 so downstream dedup matches the plain name.
_NAME_SUFFIX_RE = re.compile(r"(院士)\s*$")

_SPLIT_RE = re.compile(r"[、，,；;/]+")


def _is_tag(p: str) -> bool:
    return 2 <= len(p) <= 25 and not any(c in p for c in "。！？()（）")


def _split_interests(text: str) -> list[str]:
    """Split a research string (single/multi line, mixed separators) into
    discrete tags. Mirrors the tsinghua / shtech adapter implementation."""
    out: list[str] = []
    for line in (text or "").split("\n"):
        line = line.strip(" 　。.；;:：")
        if not line:
            continue
        for part in _SPLIT_RE.split(line):
            part = part.strip(" 　。.；;:：等以及和与")
            if _is_tag(part):
                out.append(part)
        if len(out) >= 15:
            break
    seen: set[str] = set()
    deduped: list[str] = []
    for t in out:
        if t not in seen:
            seen.add(t)
            deduped.append(t)
    return deduped[:10]


def _clean_email(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip().strip("​‌‍ ")
    if "@" not in s:
        return None
    em, _ = extract_email(s)
    return em or (s.lower() if "@" in s else None)


def _clean_name(raw: str) -> str:
    return _NAME_SUFFIX_RE.sub("", (raw or "").strip()).strip()


def _looks_like_teacher_json(body: str) -> bool:
    head = body.lstrip()[:200]
    if not head.startswith("{"):
        return False
    return '"data"' in head or '"total"' in head


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


@register
class ThszAdapter(SchoolAdapter):
    school_code = "thsz"
    supports = {"cs", "dii", "ai"}

    def parse_list(self, html: str, list_url: str) -> list[ListItem]:
        # cs / dii arrive as the teacherHome JSON envelope (POST). The ai
        # programme site is plain HTML.
        if _looks_like_teacher_json(html):
            return _parse_list_json(html, list_url)
        if "ai.sigs.tsinghua.edu.cn" in list_url:
            return _parse_list_ai(html, list_url)
        # A bare www.sigs landing page (no JSON) carries no faculty cards.
        return []

    def parse_profile(
        self, html: str, profile_url: str, list_item: ListItem
    ) -> AdvisorPartial:
        if "ai.sigs.tsinghua.edu.cn" in profile_url:
            return _parse_profile_ai(html, profile_url, list_item)
        return _parse_profile_sigs(html, profile_url, list_item)


# ---------------------------------------------------------------------------
# List — www.sigs teacherHome JSON envelope (cs / dii)
# ---------------------------------------------------------------------------


def _parse_list_json(payload: str, list_url: str) -> list[ListItem]:
    try:
        obj = json.loads(payload)
    except json.JSONDecodeError:
        return []
    rows = obj.get("data") or []
    items: list[ListItem] = []
    seen_urls: set[str] = set()
    for r in rows:
        name = _clean_name(r.get("title") or "")
        if not name:
            continue
        title = (r.get("exField1") or "").strip() or None
        if title in ("无",):
            title = None
        cn_url = (r.get("cnUrl") or "").strip()
        # teacher_search.js rewrites _s3 -> _s3/_t200 before navigation; mirror
        # it so the captured profile URL matches the live one. (No-op for the
        # bare /<slug>/main.htm form that almost all SIGS PIs use.)
        if cn_url and "_s3/_t200" not in cn_url:
            cn_url = cn_url.replace("_s3", "_s3/_t200")
        profile = absolutize(list_url, cn_url) if cn_url else None
        header = (r.get("headerPic") or "").strip()
        photo = absolutize(list_url, header) if header else None
        phone = (r.get("phone") or "").strip() or None
        if phone in ("无",):
            phone = None
        email = _clean_email(r.get("email"))
        if profile and profile in seen_urls:
            continue
        if profile:
            seen_urls.add(profile)
        items.append(
            ListItem(
                name_cn=name,
                profile_url=profile,
                title=title,
                email=email,
                phone=phone,
                photo_url=photo,
            )
        )
    return items


# ---------------------------------------------------------------------------
# List — ai.sigs.tsinghua.edu.cn /faculty (best-effort static HTML)
# ---------------------------------------------------------------------------

# Profile links are ``/faculty/info/<int>``; the visible faculty name sits in
# the anchor text or a child heading. If the page is a pure SPA the css() walk
# returns nothing and we degrade to [].
_AI_PROFILE_RE = re.compile(r"/faculty/info/\d+")


def _parse_list_ai(html: str, list_url: str) -> list[ListItem]:
    tree = parse(html)
    items: list[ListItem] = []
    seen: set[str] = set()
    for a in tree.css("a[href]"):
        href = (a.attributes.get("href") or "").strip()
        if not href or not _AI_PROFILE_RE.search(href):
            continue
        # name: anchor text, else a child heading / img alt
        name = text_of(a)
        if not name:
            h = a.css_first("h1, h2, h3, h4, h5, p, span")
            name = text_of(h) if h is not None else ""
        if not name:
            img = a.css_first("img")
            if img is not None:
                name = (img.attributes.get("alt") or "").strip()
        name = re.sub(r"\s+", "", name)
        if not name or len(name) > 20:
            continue
        # keep only CJK / Latin names (drop stray nav text)
        if not any("一" <= c <= "鿿" or c.isascii() for c in name):
            continue
        img = a.css_first("img")
        photo = None
        if img is not None:
            src = (img.attributes.get("src") or "").strip()
            if src:
                photo = absolutize(list_url, src)
        absurl = absolutize(list_url, href)
        if absurl in seen:
            continue
        seen.add(absurl)
        items.append(
            ListItem(
                name_cn=name,
                profile_url=absurl,
                photo_url=photo,
            )
        )
    return items


# ---------------------------------------------------------------------------
# Profile — www.sigs subsite /<slug>/main.htm
# ---------------------------------------------------------------------------

# Section labels recognised in the div.post.mbox header span.
_RESEARCH_LABELS: tuple[str, ...] = ("研究领域", "研究方向", "研究兴趣", "主要研究方向")
_BIO_LABELS: tuple[str, ...] = ("概况", "个人简介", "简介", "工作经历", "教育经历")
_RECRUIT_LABELS: tuple[str, ...] = ("研究生指导", "招生信息", "招生")

# Recover tag phrases from research prose:
#   "主要从事 X、Y、Z 等领域的研究工作"  /  "研究兴趣为 X、Y 等"
_INLINE_RESEARCH_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"主要从事\s*(.+?)\s*等"),
    re.compile(r"研究(?:方向|兴趣|领域)(?:主要)?(?:为|是|包括|集中(?:在|于)|聚焦于?)[：:]?\s*(.+?)\s*[。等，,；;]"),
    re.compile(r"研究(?:方向|兴趣|领域)[：:]\s*(.+?)\s*[。\n]"),
)


def _normalize_prose(text: str) -> str:
    """The CMS splits full-width runs with stray spaces ("信息论 编码 与人工
    智能"); collapse spaces between CJK chars so tag splitting works."""
    if not text:
        return ""
    # drop spaces that sit between two CJK characters
    return re.sub(r"(?<=[一-鿿])\s+(?=[一-鿿])", "", text)


def _collect_sections(tree) -> dict[str, str]:
    """Map ``post.mbox`` section label -> body text (first occurrence wins)."""
    sections: dict[str, str] = {}
    for blk in tree.css("div.post.mbox"):
        head = blk.css_first("h3.tit span.title") or blk.css_first("h3.tit")
        if head is None:
            continue
        label = text_of(head)
        if not label or label in sections:
            continue
        con = blk.css_first("div.con")
        body = con.text(separator=" ", strip=True) if con is not None else ""
        sections[label] = body
    return sections


def _extract_research(research_text: str, discipline: str | None) -> list[str]:
    prose = _normalize_prose(research_text)
    for rx in _INLINE_RESEARCH_RES:
        m = rx.search(prose)
        if m:
            tags = _split_interests(m.group(1))
            if tags:
                return tags
    # No tidy phrase — fall back to the directory discipline tag if present.
    if discipline:
        d = discipline.strip()
        if _is_tag(d):
            return [d]
    return []


def _parse_profile_sigs(
    html: str, profile_url: str, list_item: ListItem
) -> AdvisorPartial:
    tree = parse(html)

    name = list_item.name_cn
    title = list_item.title
    email = list_item.email
    email_obf = False
    phone = list_item.phone
    photo_url = list_item.photo_url

    # head card: div.news_info carries "姓名职称，导师类型  电话：…  邮箱：…  地址：…"
    head = tree.css_first("div.news_info")
    head_text = head.text(separator=" ", strip=True) if head is not None else ""
    if not name:
        h1 = tree.css_first("h1")
        if h1 is not None:
            name = _clean_name(text_of(h1))
    if not email and head_text:
        m = re.search(r"邮箱[：:]\s*([^\s，,；;]+@[^\s，,；;]+)", head_text)
        if m:
            email = _clean_email(m.group(1))
    if not phone and head_text:
        m = re.search(r"电话[：:]\s*([0-9\-+() ]{6,})", head_text)
        if m:
            phone = m.group(1).strip() or None
    if not title and head_text:
        for kw in _FACULTY_TITLE_KEYWORDS:
            if kw in head_text:
                title = kw
                break

    sections = _collect_sections(tree)

    research_text = ""
    for key in _RESEARCH_LABELS:
        if sections.get(key):
            research_text = sections[key]
            break
    research_tags = _extract_research(research_text, list_item.title)

    bio: str | None = None
    # Prefer the research-area prose as a bio when there's no dedicated 简介,
    # since 概况 is empty on most SIGS profiles.
    bio_candidates: list[str] = []
    for key in _BIO_LABELS:
        if sections.get(key):
            bio_candidates.append(sections[key])
    if research_text:
        bio_candidates.insert(1, research_text)  # after 概况/简介 if any
    for cand in bio_candidates:
        c = _normalize_prose(cand).strip()
        if c:
            bio = c[:1500]
            break

    # recruit signal — scan only the section bodies, never the global nav.
    scope_parts = [head_text]
    for key in _RECRUIT_LABELS:
        if sections.get(key):
            scope_parts.append(sections[key])
    scope_text = " ".join(p for p in scope_parts if p)
    recruit_chunks = find_recruit_paragraphs(scope_text) if scope_text else []
    raw_quota_text = "\n\n".join(recruit_chunks[:3]) if recruit_chunks else None
    is_recruiting = True if recruit_chunks else None

    # photo fallback from the head card
    if photo_url is None and head is not None:
        parent = head.parent
        img = parent.css_first("img") if parent is not None else None
        if img is not None:
            src = (img.attributes.get("src") or "").strip()
            if src:
                photo_url = absolutize(profile_url, src)

    return AdvisorPartial(
        name_cn=name,
        title=title,
        email=email,
        email_obfuscated=email_obf,
        phone=phone,
        photo_url=photo_url,
        homepage=profile_url,
        bio_text=bio,
        research_interests=research_tags,
        raw_quota_text=raw_quota_text,
        is_recruiting=is_recruiting,
        source_url=profile_url,
    )


# ---------------------------------------------------------------------------
# Profile — ai.sigs.tsinghua.edu.cn /faculty/info/<id> (best-effort)
# ---------------------------------------------------------------------------


def _parse_profile_ai(
    html: str, profile_url: str, list_item: ListItem
) -> AdvisorPartial:
    """The AI-programme site could not be reached from the VPS, so this is a
    structure-agnostic best-effort: pull a main-content container, recover an
    email + research/bio prose from its text. If the page is an empty SPA we
    just return the list-page fields."""
    tree = parse(html)
    content = (
        tree.css_first("div.news_info")
        or tree.css_first("article")
        or tree.css_first("div.content")
        or tree.css_first("div.main")
        or tree.body
    )
    scope_text = content.text(separator="\n", strip=True) if content is not None else ""

    name = list_item.name_cn
    if not name:
        h1 = tree.css_first("h1")
        if h1 is not None:
            name = _clean_name(text_of(h1))

    email = list_item.email
    email_obf = False
    if not email and scope_text:
        email, email_obf = extract_email(scope_text)

    research_tags = _extract_research(scope_text, None)

    bio: str | None = None
    norm = _normalize_prose(scope_text)
    m = re.search(r"研究(?:方向|兴趣|领域)[：:]?\s*(.{10,400})", norm)
    if m:
        bio = m.group(1).strip()[:1000]

    recruit_chunks = find_recruit_paragraphs(scope_text) if scope_text else []
    raw_quota_text = "\n\n".join(recruit_chunks[:3]) if recruit_chunks else None

    return AdvisorPartial(
        name_cn=name,
        title=list_item.title,
        email=email,
        email_obfuscated=email_obf,
        phone=list_item.phone,
        photo_url=list_item.photo_url,
        homepage=profile_url,
        bio_text=bio,
        research_interests=research_tags,
        raw_quota_text=raw_quota_text,
        is_recruiting=True if recruit_chunks else None,
        source_url=profile_url,
    )
