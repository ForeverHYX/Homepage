"""Annotated arXiv papers for the daily reader.

The recommendation carries versioned annotations. Legacy day files are
still readable from disk. Only explicitly mirrorable HTML is stored locally.
Other articles are fetched directly by the visitor from the canonical source.

The paper page is third-party markup rendered inside a site that also serves a
logged-in owner, so it passes through a strict allowlist: only document
structure, MathML and a small SVG subset survive, with ``ltx_`` classes only,
prefixed ids, and links limited to https and to this paper's own directory.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import gzip
import json
import logging
import os
import re
import tempfile
import threading
import time
from html import escape
from io import BytesIO
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

import nh3

from app.cache import cache_by_mtime, cache_by_signature
from app.config import CONTENT_DIR
from app.daily import DEFAULT_DAILY_BASE_URL


logger = logging.getLogger(__name__)

USER_AGENT = "foreverhyx-homepage/1.0"
# Permanent storage: one annotation day file per run date, plus sanitized paper bodies.
PAPERS_DIR = Path(os.getenv("HOMEPAGE_PAPERS_DIR", CONTENT_DIR / "papers"))
# Bumped whenever the sanitizer changes, so bodies cached before then are rebuilt.
SANITIZER_VERSION = 2
REQUEST_TIMEOUT = 12
# Pages arrive compressed from GitHub Pages; this server's link needs a few seconds for one.
PAGE_TIMEOUT = 25
MAX_DAY_BYTES = 8_000_000
MAX_PAGE_BYTES = 16_000_000
MAX_BODY_CHARS = 4_000_000
# Days inside the retention window are re-read from the live site, because a
# rerun can still add papers to them; older days only exist here.
RETENTION_DAYS = 45
# A day file can still grow: a rerun after the model quota resets adds the papers
# that failed the first time. Re-reading it is one small request, so check often.
DAY_FRESH_SECONDS = 30 * 60
DAY_RETRY_SECONDS = 120
# The reader varies with the login state through the base template, so it is
# cached by the browser only and never by a shared cache.
READER_CACHE_CONTROL = "private, max-age=300"
CATEGORIES = {
    "problem": "问题与动机",
    "idea": "核心思路",
    "method": "方法细节",
    "evidence": "实验证据",
    "conclusion": "结论与局限",
    "terminology": "术语与背景",
}

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_PAPER_ID = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z][a-z.-]+/\d{7})(?:v\d+)?")
_VERSION = re.compile(r"v\d+")
_VERSION_TRAILING = re.compile(r"v\d+$")
_ARXIV_PAGE_URL = re.compile(
    r"https://arxiv\.org/html/((?:\d{4}\.\d{4,5}|[a-z][a-z.-]+/\d{7})(v\d+))"
)
_ID_VALUE = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,200}")
_LTX_CLASS = re.compile(r"ltx_[A-Za-z0-9_-]{0,60}")
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# --- sanitizer allowlist ---------------------------------------------------------

_CONTENT_TAGS = frozenset(
    "a abbr acronym address b bdi bdo big blockquote br caption cite code dd del details dfn div dl dt em "
    "figcaption figure h1 h2 h3 h4 h5 h6 hr i img ins kbd li mark ol p pre q s samp section small span strike "
    "strong sub summary sup table tbody td tfoot th thead tr tt u ul var wbr".split()
)
_MATHML_TAGS = frozenset(
    "math semantics mrow mi mn mo ms mtext mspace mover munder munderover msub msup msubsup mfrac msqrt mroot "
    "mstyle merror mpadded mphantom menclose mtable mtr mtd mlabeledtr maction mmultiscripts mprescripts none".split()
)
_SVG_TAGS = frozenset(
    "svg g defs path circle ellipse line rect polygon polyline text tspan foreignObject clipPath mask pattern "
    "linearGradient radialGradient stop marker symbol use desc".split()
)
_ALLOWED_TAGS = _CONTENT_TAGS | _MATHML_TAGS | _SVG_TAGS
_MATHML_ATTRIBUTES = frozenset(
    "mathvariant scriptlevel mathsize displaystyle scriptminsize scriptsizemultiplier lspace rspace stretchy fence "
    "symmetric largeop movablelimits accent accentunder maxsize minsize linethickness numalign denomalign rowalign "
    "columnalign columnlines rowlines frame framespacing equalrows equalcolumns rowspan colspan notation voffset "
    "width height depth linebreak actiontype selection open close separators".split()
)
_SVG_ATTRIBUTES = frozenset(
    "viewBox preserveAspectRatio overflow width height transform d fill stroke stroke-width stroke-linecap stroke-linejoin "
    "stroke-dasharray stroke-dashoffset fill-rule fill-opacity stroke-opacity opacity clip-rule x y x1 y1 x2 y2 "
    "cx cy r rx ry points text-anchor font-size font-style font-weight offset stop-color stop-opacity "
    "gradientUnits gradientTransform spreadMethod fx fy fr markerWidth markerHeight refX refY orient markerUnits "
    "patternUnits patternTransform maskUnits maskContentUnits clipPathUnits requiredExtensions".split()
)
# Tag-specific sets come last: they extend the per-family sets instead of being replaced by them.
_ALLOWED_ATTRIBUTES = {
    "*": {"id", "class", "hidden", "title", "lang", "dir"},
    "a": {"href"},
    "img": {"src", "alt", "width", "height"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan"},
    "li": {"value"},
    "ol": {"start", "type"},
    **{tag: _MATHML_ATTRIBUTES for tag in _MATHML_TAGS},
    **{tag: _SVG_ATTRIBUTES for tag in _SVG_TAGS},
    "math": _MATHML_ATTRIBUTES | {"alttext", "display"},
    "use": _SVG_ATTRIBUTES | {"href", "xlink:href"},
}
_LINK_ATTRIBUTES = {"href", "src", "xlink:href"}
# Dropped with their content by the first pass: they never carry article text.
_DROP_TAGS = frozenset(
    "script style noscript template nav footer head title link meta base iframe frame frameset embed applet "
    "form input button select textarea option canvas video audio source track annotation annotation-xml dialog "
    "slot portal".split()
)
_DROP_CLASSES = frozenset(
    {
        "ltx_TOC",
        "ltx_listing_data",
        "ltx_page_logo",
        "ltx_page_usage",
        "ltx_page_footer",
        "ltx_page_navbar",
    }
)
_VOID_TAGS = frozenset(
    "area base br col embed hr img input link meta param source track wbr".split()
)
_ANCHOR_TAG = re.compile(r"<a\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>")
_ANCHOR_TARGET = re.compile(r'\s(?:target="_blank"|rel="[^"]*")')
# A stray </p> in the source makes an HTML parser add an empty paragraph that the annotation offsets never counted.
_EMPTY_PARAGRAPH = re.compile(r"<p></p>")


def normalize_paper_id(value: Any) -> str:
    """A bare arXiv id without its version, or "" when the value is not one."""
    text = _CONTROL_CHARS.sub("", str(value or "")).strip().lower()
    if "://" in text:
        text = text.rstrip("/").rsplit("/", 1)[-1]
    if not _PAPER_ID.fullmatch(text):
        return ""
    return _VERSION_TRAILING.sub("", text)


# --- annotation days -------------------------------------------------------------


def annotation_day_url(run_date: str, base_url: str = DEFAULT_DAILY_BASE_URL) -> str:
    return f"{base_url.rstrip('/')}/papers/{run_date}.json"


def fetch_annotation_day(
    run_date: str,
    *,
    base_url: str = DEFAULT_DAILY_BASE_URL,
    timeout: int = REQUEST_TIMEOUT,
) -> dict[str, Any] | None:
    """The published annotations of one run date, or None when the runner has not published that date."""
    request = Request(
        annotation_day_url(run_date, base_url),
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read(MAX_DAY_BYTES).decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    if not is_annotation_day(payload, run_date):
        raise ValueError("unexpected annotation day format")
    return payload


def is_annotation_day(payload: Any, run_date: str) -> bool:
    return (
        isinstance(payload, dict)
        and payload.get("run_date") == run_date
        and isinstance(payload.get("papers"), list)
    )


_DAY_CACHE: dict[str, tuple[float, dict[str, Any] | None]] = {}
_DAY_LOCK = threading.Lock()
_DAY_LOAD_LOCKS: dict[str, threading.Lock] = {}
_WARMED_DATES: set[str] = set()


def _day_path(run_date: str, papers_dir: Path | None = None) -> Path:
    return (papers_dir or PAPERS_DIR) / f"{run_date}.json"


def _read_day_file(path: Path) -> dict[str, Any] | None:
    def load() -> dict[str, Any] | None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    return cache_by_mtime(path, load, namespace="paper-reader-day")


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle_fd, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(handle_fd, "wb") as handle:
            handle.write(data)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _is_recent(run_date: str, moment: float) -> bool:
    today = datetime.fromtimestamp(moment, timezone.utc).date()
    return run_date >= (today - timedelta(days=RETENTION_DAYS)).isoformat()


def load_annotation_day(
    run_date: str,
    *,
    fetcher: Callable[[str], dict[str, Any] | None] | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """The annotations of one run date.

    Recent dates are re-read from the live site, since a rerun can still add
    papers to them, and every copy that arrives is kept permanently. A date
    that is only stored here, or that the site does not have, is remembered
    for a few minutes so a missing day is not requested on every page view.
    """
    if not _DATE.fullmatch(run_date or ""):
        return None
    moment = time.time() if now is None else now
    with _DAY_LOCK:
        cached = _DAY_CACHE.get(run_date)
        if cached and cached[0] > moment:
            return cached[1]
        load_lock = _DAY_LOAD_LOCKS.setdefault(run_date, threading.Lock())
    with load_lock:
        with _DAY_LOCK:
            cached = _DAY_CACHE.get(run_date)
            if cached and cached[0] > moment:
                return cached[1]
        value, ttl = _resolve_day(run_date, fetcher or fetch_annotation_day, moment)
        with _DAY_LOCK:
            _DAY_CACHE[run_date] = (moment + ttl, value)
            while len(_DAY_CACHE) > 64:
                _DAY_CACHE.pop(next(iter(_DAY_CACHE)))
        return value


def _resolve_day(
    run_date: str,
    fetcher: Callable[[str], dict[str, Any] | None],
    moment: float,
) -> tuple[dict[str, Any] | None, float]:
    path = _day_path(run_date)
    stored = _read_day_file(path)
    if not _is_recent(run_date, moment):
        return stored, DAY_FRESH_SECONDS
    try:
        remote = fetcher(run_date)
    except Exception as exc:
        logger.info("annotations for %s were not fetched: %s", run_date, exc.__class__.__name__)
        return stored, DAY_RETRY_SECONDS
    if remote is None or not is_annotation_day(remote, run_date):
        return stored, DAY_RETRY_SECONDS
    if remote != stored:
        try:
            _write_bytes(path, json.dumps(remote, ensure_ascii=False).encode("utf-8"))
        except OSError as exc:
            logger.warning(
                "annotations for %s were not stored: %s", run_date, exc.__class__.__name__
            )
    return remote, DAY_FRESH_SECONDS


def clear_paper_reader_caches() -> None:
    """Forget the remembered days and the warmed dates, e.g. after files were placed by hand."""
    with _DAY_LOCK:
        _DAY_CACHE.clear()
    _WARMED_DATES.clear()


def find_paper_annotations(
    run_date: str,
    paper_id: str,
    *,
    fetcher: Callable[[str], dict[str, Any] | None] | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """The validated annotations of one paper, or None when the runner has none for it."""
    wanted = normalize_paper_id(paper_id)
    if not wanted:
        return None
    day = load_annotation_day(run_date, fetcher=fetcher, now=now)
    for raw in (day or {}).get("papers", []):
        if isinstance(raw, dict) and normalize_paper_id(raw.get("paper_id")) == wanted:
            return sanitize_annotations(raw, wanted)
    return None


def _text(value: Any, limit: int) -> str:
    return _CONTROL_CHARS.sub("", " ".join(str(value or "").split()))[:limit]


def _count(value: Any, default: int = 0) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if 0 <= number <= 5_000_000 else default


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def sanitize_annotations(
    raw: dict[str, Any], paper_id: str, *, allow_empty: bool = False
) -> dict[str, Any] | None:
    """Keep only well-formed annotation data; every field is treated as untrusted text."""
    version_match = _VERSION.search(str(raw.get("version") or "")) or _VERSION.search(
        str(raw.get("html_url") or "")
    )
    version = version_match.group(0) if version_match else ""
    license_raw = raw.get("license") if isinstance(raw.get("license"), dict) else {}
    allow_full_text = license_raw.get("allow_full_text") is True
    # The page is only ever fetched under the name this paper's own id and version imply.
    page_file = _text(raw.get("html_file"), 120)
    if page_file != f"{paper_id.replace('/', '-')}{version}.html.gz" or not allow_full_text:
        page_file = ""
    highlights = []
    for item in _list(raw.get("highlights"))[:200]:
        if not isinstance(item, dict):
            continue
        start, end = _count(item.get("start")), _count(item.get("end"))
        quote, note = _text(item.get("quote"), 4000), _text(item.get("note_zh"), 4000)
        if end <= start or not quote or not note:
            continue
        category = item.get("category") if item.get("category") in CATEGORIES else "method"
        highlights.append(
            {
                "n": len(highlights) + 1,
                "block": _count(item.get("block")),
                "block_id": _text(item.get("block_id"), 200),
                "start": start,
                "end": end,
                "quote": quote,
                "quote_text": _text(item.get("quote_text"), 4000) or quote,
                "category": category,
                "category_zh": CATEGORIES[category],
                "title_zh": _text(item.get("title_zh"), 200) or CATEGORIES[category],
                "note_zh": note,
                "section": _text(item.get("section"), 300),
            }
        )
    if not highlights and not allow_empty:
        return None
    reading_path = [
        step
        for step in (_text(step, 400) for step in _list(raw.get("reading_path_zh"))[:12])
        if step
    ]
    terms = []
    for term in _list(raw.get("terms")):
        if len(terms) >= 24:
            break
        if not isinstance(term, dict):
            continue
        name, explanation = _text(term.get("term"), 160), _text(term.get("zh"), 400)
        if name and explanation:
            terms.append({"term": name, "zh": explanation})
    return {
        "paper_id": paper_id,
        "version": version,
        "title": _text(raw.get("title"), 600),
        "abs_url": f"https://arxiv.org/abs/{paper_id}{version}",
        "pdf_url": f"https://arxiv.org/pdf/{paper_id}{version}",
        "html_url": f"https://arxiv.org/html/{paper_id}{version}",
        "html_file": page_file,
        "license": {
            "key": _text(license_raw.get("key"), 80),
            "name": _text(license_raw.get("name"), 120) or "arXiv",
            "url": _license_url(license_raw.get("url")),
            "allow_full_text": allow_full_text,
        },
        "overview_zh": _text(raw.get("overview_zh"), 4000),
        "reading_path_zh": reading_path,
        "terms": terms,
        "prompt_blocks": [_count(value) for value in _list(raw.get("prompt_blocks"))[:5000]],
        "paragraph_count": _count(raw.get("paragraph_count")),
        "highlights": highlights,
    }


def _license_url(value: Any) -> str:
    url = _text(value, 300)
    parsed = urlsplit(url)
    if parsed.scheme == "https" and parsed.netloc in {"creativecommons.org", "arxiv.org"}:
        return url
    return ""


# --- paper pages -----------------------------------------------------------------


def page_file_url(html_file: str, base_url: str = DEFAULT_DAILY_BASE_URL) -> str:
    return f"{base_url.rstrip('/')}/papers/html/{html_file}"


def fetch_paper_page(
    html_file: str,
    *,
    base_url: str = DEFAULT_DAILY_BASE_URL,
    timeout: int = PAGE_TIMEOUT,
) -> str:
    """Download and decompress one published paper page."""
    request = Request(page_file_url(html_file, base_url), headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=timeout) as response:
        data = response.read(MAX_PAGE_BYTES)
    with gzip.GzipFile(fileobj=BytesIO(data)) as stream:
        raw = stream.read(MAX_PAGE_BYTES + 1)
    if len(raw) > MAX_PAGE_BYTES:
        raise ValueError("oversize HTML")
    return raw.decode("utf-8", errors="replace")


def _body_path(annotations: dict[str, Any], papers_dir: Path | None = None) -> Path:
    stem = f"{annotations['paper_id'].replace('/', '-')}{annotations['version']}"
    return (papers_dir or PAPERS_DIR) / "body" / f"{stem}.r{SANITIZER_VERSION}.html"


def load_paper_body(
    annotations: dict[str, Any],
    *,
    fetcher: Callable[[str], str] | None = None,
    papers_dir: Path | None = None,
) -> str:
    """The sanitized article body, fetched and stored permanently the first time it is needed."""
    path = _body_path(annotations, papers_dir)
    signature = _file_signature(path)
    if signature is not None:
        return cache_by_signature(
            str(path),
            signature,
            lambda: path.read_text(encoding="utf-8"),
            namespace="paper-reader-body",
        )
    page = (fetcher or fetch_paper_page)(annotations["html_file"])
    body = sanitize_paper_page(page, annotations["html_url"])
    if not body:
        raise ValueError("the paper page has no article")
    _write_bytes(path, body.encode("utf-8"))
    return body


def _file_signature(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


class _ArticleExtractor(HTMLParser):
    """First pass: keep the article's own markup, drop what never carries text, turn objects into images."""

    def __init__(self, page_base: str, paper_dir: str) -> None:
        super().__init__(convert_charrefs=True)
        self.page_base = page_base
        self.paper_dir = paper_dir
        self.parts: list[str] = []
        self.article_depth = 0
        self.stack: list[tuple[str, bool]] = []
        self.objects = 0

    def _own_image(self, source: str) -> bool:
        """Only a picture stored in the paper's own directory on arXiv is worth turning into an image."""
        return _resolve_asset(self.page_base, self.paper_dir, source) is not None

    def _inside(self) -> bool:
        return self.article_depth > 0 and not any(dropped for _, dropped in self.stack)

    def _emit(self, tag: str, attrs: dict[str, str]) -> None:
        if tag in _SVG_TAGS:
            for declaration in attrs.get("style", "").split(";"):
                name, _, value = declaration.partition(":")
                if name.strip() in {"fill", "stroke"} and value.strip() == "none":
                    attrs[name.strip()] = "none"
        pieces = [f"<{tag}"]
        for name, value in attrs.items():
            if name.startswith("on") or name in {"style", "srcset"}:
                continue
            if name == "hidden":
                pieces.append(' hidden=""')
                continue
            pieces.append(f' {name}="{escape(value, quote=True)}"')
        pieces.append(">")
        self.parts.append("".join(pieces))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attributes = {name.lower(): value or "" for name, value in attrs}
        if tag in _VOID_TAGS:
            if self._inside():
                self._emit(tag, attributes)
            return
        # An object's fallback content is skipped like any other dropped subtree, but the object itself becomes an image.
        skipped = (
            tag in _DROP_TAGS
            or tag == "object"
            or bool(set(attributes.get("class", "").split()) & _DROP_CLASSES)
        )
        inside = self._inside()
        if tag == "article" and "ltx_document" in attributes.get("class", "").split():
            self.article_depth += 1
        self.stack.append((tag, skipped))
        if not inside:
            return
        if tag == "object":
            self.objects += 1
            if attributes.get("type", "").lower().startswith("image/") and self._own_image(
                attributes.get("data", "")
            ):
                image = {
                    "src": attributes["data"],
                    "class": " ".join(
                        sorted(
                            name
                            for name in attributes.get("class", "").split()
                            if name.startswith("ltx_")
                        )
                    ),
                    "alt": attributes.get("aria-label") or "Refer to caption",
                }
                for key in ("width", "height"):
                    if attributes.get(key):
                        image[key] = attributes[key]
                self._emit("img", image)
        elif not skipped:
            self._emit(tag, attributes)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _VOID_TAGS:
            self.handle_starttag(tag, attrs)
            return
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _VOID_TAGS:
            return
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] != tag:
                continue
            for name, skipped in reversed(self.stack[index:]):
                if self.article_depth > 0 and not skipped:
                    self.parts.append(f"</{name}>")
                if name == "article":
                    self.article_depth -= 1
            del self.stack[index:]
            return

    def handle_data(self, data: str) -> None:
        if self._inside():
            self.parts.append(escape(data, quote=False))


def sanitize_paper_page(page_html: str, html_url: str) -> str:
    """Reduce an arXiv HTML page to the sanitized markup of its article."""
    match = _ARXIV_PAGE_URL.match(str(html_url or "").strip())
    if not match:
        return ""
    # The page lives at https://arxiv.org/html/<id><version> with no trailing slash, so relative
    # references such as "<id><version>/fig.svg" resolve against /html/, exactly as in a browser.
    page_base = "https://arxiv.org/html/"
    paper_dir = f"{page_base}{match.group(1)}/"
    extractor = _ArticleExtractor(page_base, paper_dir)
    try:
        extractor.feed(page_html[:MAX_PAGE_BYTES])
        extractor.close()
    except (ValueError, RecursionError) as exc:
        logger.warning("paper page could not be read: %s", exc.__class__.__name__)
        return ""
    article = "".join(extractor.parts)
    if len(article) > MAX_BODY_CHARS:
        return ""
    cleaned = nh3.clean(
        article,
        tags=_ALLOWED_TAGS,
        attributes=_ALLOWED_ATTRIBUTES,
        clean_content_tags={"annotation", "annotation-xml"},
        url_schemes={"https"},
        attribute_filter=lambda tag, attribute, value: _filter_attribute(
            page_base, paper_dir, tag, attribute, value
        ),
        id_prefix="pr-",
        link_rel="noopener noreferrer",
        set_tag_attribute_values={
            "a": {"target": "_blank"},
            "img": {"loading": "lazy", "decoding": "async", "referrerpolicy": "no-referrer"},
        },
        strip_comments=True,
    )
    return _EMPTY_PARAGRAPH.sub("", _close_fragment_links(cleaned))


def _resolve_asset(page_base: str, paper_dir: str, value: str) -> str | None:
    """An image address under the paper's own directory, or None."""
    if "\\" in value or any(char.isspace() for char in value):
        return None
    clean = _CONTROL_CHARS.sub("", value)
    for base in (page_base, paper_dir):
        absolute = urljoin(base, clean)
        parsed = urlsplit(absolute)
        if (
            absolute.startswith(paper_dir)
            and parsed.scheme == "https"
            and not parsed.username
            and not parsed.password
        ):
            return absolute
    return None


def _filter_attribute(
    page_base: str, paper_dir: str, tag: str, attribute: str, value: str
) -> str | None:
    """Rewrite or drop one attribute; everything that leaves here is absolute, local or gone."""
    value = str(value).strip()
    if attribute == "class":
        kept = list(dict.fromkeys(name for name in value.split() if _LTX_CLASS.fullmatch(name)))
        return " ".join(kept[:16]) or None
    if attribute == "id":
        return value if _ID_VALUE.fullmatch(value) else None
    if attribute in {"fill", "stroke", "stop-color"}:
        return value if re.fullmatch(r"#[a-fA-F0-9]{3,8}|[a-zA-Z]{1,24}", value) else None
    if attribute not in _LINK_ATTRIBUTES:
        return value
    if "\\" in value:
        return None
    if value.startswith("#"):
        # Page-internal targets, written the way the ids are: prefixed, so they cannot reach the site's own ids.
        return f"#pr-{value[1:]}" if _ID_VALUE.fullmatch(value[1:]) else None
    if tag == "use" or attribute == "xlink:href":
        return None
    if attribute == "src":
        # Images stay inside the paper's own directory on arXiv.
        return _resolve_asset(page_base, paper_dir, value)
    absolute = urljoin(page_base, _CONTROL_CHARS.sub("", value).replace(" ", "%20"))
    parsed = urlsplit(absolute)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        return None
    return absolute


def _close_fragment_links(html: str) -> str:
    """Links inside the article must not open a new tab; nh3 has already added target and rel to every link."""

    def fix(match: re.Match[str]) -> str:
        tag = match.group(0)
        if 'href="#' in tag or " href=" not in tag:
            return _ANCHOR_TARGET.sub("", tag)
        return tag

    return _ANCHOR_TAG.sub(fix, html)


# --- wiring ----------------------------------------------------------------------


def is_mirrorable(annotations: dict[str, Any] | None) -> bool:
    return bool(
        annotations and annotations["html_file"] and annotations["license"]["allow_full_text"]
    )


def _item_annotations(item, paper_id, run_date, fetcher=None, now=None):
    """Pin highlights and mirrors to the exact arXiv revision in the digest."""
    raw = item.get("paper_reader") or {}
    version = ""
    for key in ("id", "paper_url", "pdf_url"):
        candidate = str(item.get(key) or "").rstrip("/")
        if normalize_paper_id(candidate) == paper_id and (
            match := _VERSION_TRAILING.search(candidate)
        ):
            version = match[0]
            break
    if raw.get("schema") == 2:
        rev = str(raw.get("version") or "")
        if re.fullmatch(r"v[1-9]\d{0,4}|", rev) and (not version or version == rev):
            version = rev
            raw = {**raw, "html_file": "", "license": {}, "html_url": ""}
            if version and raw.get("mirror") is True:
                raw["html_file"] = f"{paper_id}{version}.html.gz"
                raw["license"] = {
                    "name": "CC BY 4.0",
                    "allow_full_text": True,
                    "url": "https://creativecommons.org/licenses/by/4.0/",
                }
            notes = sanitize_annotations(raw, paper_id)
            if notes:
                return notes
    elif fetcher or (_DATE.fullmatch(run_date or "") and _read_day_file(_day_path(run_date))):
        # Old day endpoints have been retired. Never block navigation on a missing day.
        legacy = find_paper_annotations(
            run_date, paper_id, fetcher=fetcher or (lambda date: None), now=now
        )
        if legacy and (not version or version == legacy["version"]):
            return legacy
    points = item.get("key_points_zh") or item.get("key_points") or []
    return sanitize_annotations(
        {
            "version": version,
            "overview_zh": item.get("headline_zh") or item.get("tldr") or item.get("abstract"),
            "terms": [
                {"term": point.get("label"), "zh": point.get("text")}
                for point in points[:4]
                if isinstance(point, dict)
            ],
        },
        paper_id,
        allow_empty=True,
    )


def resolve_paper_reader(
    item: dict[str, Any],
    run_date: str,
    *,
    fetcher: Callable[[str], dict[str, Any] | None] | None = None,
    page_fetcher: Callable[[str], str] | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Return a reader for every arXiv paper, including archives without notes."""
    if str(item.get("item_type", "")).lower() == "repository":
        return None
    paper_id = normalize_paper_id(item.get("id") or item.get("paper_id"))
    if not paper_id:
        return None
    annotations = _item_annotations(item, paper_id, run_date, fetcher, now)
    reader: dict[str, Any] = {
        "annotations": annotations,
        "mirror": False,
        "body_html": "",
        "body_pending": False,
    }
    if is_mirrorable(annotations):
        if not fetcher and not page_fetcher and not _body_path(annotations).is_file():
            reader["body_pending"] = True
            return reader
        try:
            reader["body_html"] = load_paper_body(annotations, fetcher=page_fetcher)
            reader["mirror"] = True
        except Exception as exc:
            logger.info(
                "paper body for %s is not available yet: %s", paper_id, exc.__class__.__name__
            )
            reader["body_pending"] = True
    return reader


def prefetch_paper_body(reader: dict[str, Any]) -> None:
    """Store a mirrorable paper's body for the next visit; used when this visit could not wait for it."""
    annotations = reader.get("annotations") or {}
    if not reader.get("body_pending") or not is_mirrorable(annotations):
        return
    try:
        load_paper_body(annotations)
    except Exception as exc:
        logger.info(
            "paper body for %s was not prefetched: %s",
            annotations.get("paper_id"),
            exc.__class__.__name__,
        )


def build_annotation_guide(reader: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """What the regular article page needs to list the notes when the paper is not shown in full."""
    annotations = reader["annotations"]
    return {
        "count": len(annotations["highlights"]),
        "overview_zh": annotations["overview_zh"],
        "reading_path_zh": annotations["reading_path_zh"],
        "terms": annotations["terms"],
        "highlights": annotations["highlights"],
        "abs_url": annotations["abs_url"],
        "pdf_url": annotations["pdf_url"],
        "html_url": annotations["html_url"],
        "license_name": annotations["license"]["name"],
        "license_url": annotations["license"]["url"],
        # Mirrorable, but the page has not arrived yet: the next visit shows it in full.
        "full_text_pending": bool(reader.get("body_pending")),
    }


def schedule_warm_up(background_tasks: Any, payload: dict[str, Any]) -> None:
    """Fetch the day's mirrorable papers once per process, after the response has been sent."""
    run_date = str(payload.get("selected_date") or payload.get("run_date") or "")
    if background_tasks is not None and needs_warm_up(run_date):
        background_tasks.add_task(
            warm_daily_paper_bodies, run_date, list(payload.get("items") or [])
        )


def needs_warm_up(run_date: str) -> bool:
    return bool(_DATE.fullmatch(run_date or "")) and run_date not in _WARMED_DATES


def warm_daily_paper_bodies(run_date: str, items: list[dict[str, Any]]) -> dict[str, int]:
    """Bring every mirrorable paper of one day into storage, so no visitor waits for a download."""
    result = {"loaded": 0, "failed": 0, "already": 0}
    if not needs_warm_up(run_date):
        return result
    _WARMED_DATES.add(run_date)
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        paper_id = normalize_paper_id(item.get("id") or item.get("paper_id"))
        if not paper_id or paper_id in seen:
            continue
        seen.add(paper_id)
        try:
            annotations = _item_annotations(item, paper_id, run_date)
        except Exception as exc:
            logger.warning("annotations for %s were not read: %s", paper_id, exc.__class__.__name__)
            continue
        if not is_mirrorable(annotations):
            continue
        if _file_signature(_body_path(annotations)) is not None:
            result["already"] += 1
            continue
        try:
            load_paper_body(annotations)
        except Exception as exc:
            logger.info("paper body for %s was not warmed: %s", paper_id, exc.__class__.__name__)
            result["failed"] += 1
        else:
            result["loaded"] += 1
    if result["loaded"] or result["failed"]:
        logger.info("paper bodies for %s: %s", run_date, result)
    return result
