"""The paper reader puts third-party markup and model-written text inside the
site, so its sanitizer, its data handling and its page routing are pinned here."""

import gzip
import json
import re
import tempfile
import time
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import paper_reader
from app.daily import _normalize_item, build_daily_payload
from app.main import app
from app.routers import pages


ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "static"
TEMPLATE_DIR = ROOT / "app" / "templates"
PAPER_URL = "https://arxiv.org/html/2611.00001v2"
PAPER_FILE = "2611.00001v2.html.gz"
RUN_DATE = "2026-11-24"

# A compact arXiv HTML page: site chrome around one LaTeXML article.
PAPER_PAGE = """<!DOCTYPE html><html><head><title>[2611.00001] A Sample Paper</title>
<link rel="stylesheet" href="https://static.arxiv.org/static/css/latexml.css">
<script src="https://static.arxiv.org/static/chrome.js"></script><style>body{color:red}</style></head><body>
<a id="license-tr" href="https://info.arxiv.org/help/license/index.html#licenses-available">License: CC BY 4.0</a>
<nav class="ltx_TOC"><ul class="ltx_toclist"><li><a href="#S1">Introduction</a></li></ul></nav>
<div class="ltx_page_logo"><a href="https://arxiv.org">arXiv</a></div>
<article class="ltx_document" onload="alert(1)">
<h1 class="ltx_title ltx_title_document">A Sample Paper</h1>
<section id="S1" class="ltx_section"><h2 class="ltx_title ltx_title_section"><span class="ltx_tag ltx_tag_section">1 </span>Introduction</h2>
<div class="ltx_para"><p id="S1.p1" class="ltx_p">We study <em>caches</em> with 2<math alttext="\\times" display="inline"><semantics><mo>×</mo><annotation encoding="application/x-tex">\times</annotation></semantics></math> the bandwidth.<span class="ltx_note ltx_role_footnote"><sup class="ltx_note_mark">1</sup><span class="ltx_note_content">A footnote.</span></span> See <a href="#S2" class="ltx_ref">§2</a> and <a href="https://github.com/example/project">the code</a>.<br>Second line.</p></div>
<figure class="ltx_figure"><object type="image/svg+xml" data="2611.00001v2/fig.svg" class="ltx_graphics ltx_centering" style="aspect-ratio:5/2" width="300" height="120"><p></p></object><figcaption class="ltx_caption">Figure 1: <span class="ltx_text">The sample system.</span></figcaption></figure>
</section>
<section id="S2" class="ltx_section"><h2 class="ltx_title ltx_title_section">Evaluation</h2><img src="x1.png" alt="Plot" width="400" height="200"><p id="S2.p1" class="ltx_p">It works within 9%.</p>
<div class="ltx_listing"><div class="ltx_listing_data"><a href="data:text/plain;base64,aGlkZGVu">aGlkZGVu</a></div><div class="ltx_listingline">x = 1</div></div></section>
<section id="bib" class="ltx_bibliography"><h2 class="ltx_title ltx_title_bibliography">References</h2><ul><li class="ltx_bibitem">Someone. A reference.</li></ul></section>
</article>
<footer class="arxiv-html-footer"><div class="ltx_page_usage">Experimental</div></footer>
</body></html>"""

HOSTILE_ARTICLE = """<article class="ltx_document"><p id="x" class="ltx_p" onclick="alert(1)" style="position:fixed">Hi<script>alert(1)</script><img src="x.png" onerror="alert(1)"><a href="javascript:alert(1)">js</a><a href="#S1">in</a><a href="/abs/a">rel-abs</a><a href="http://old.example">http</a><a href="https://user:pw@arxiv.org/html/2611.00001v2/a.png">creds</a>
<math alttext="x^2"><semantics><msup><mi>x</mi><mn>2</mn></msup><annotation encoding="application/x-tex"><script>alert(2)</script>x^2</annotation><annotation-xml encoding="text/html"><img src=x onerror=alert(3)></annotation-xml></semantics></math>
<svg viewBox="0 0 10 10" onload="alert(4)"><script>alert(4)</script><foreignObject width="4" height="4"><img src="https://evil.example/track.png" onerror="alert(5)"><a href="javascript:void(0)">z</a></foreignObject><use href="https://evil.example/x.svg#a"></use><use href="#g1"></use><a href="https://evil.example">svga</a></svg>
<form action="https://evil.example"><input name="a"><button formaction="javascript:alert(1)">go</button></form><iframe src="https://evil.example"></iframe><video src="https://evil.example/v"></video>
<object data="https://evil.example/x.svg" type="image/svg+xml"></object><object data="../escape.png" type="image/png"></object><object data="a.svg" type="image/svg+xml" class="ltx_graphics">fallback</object>
<img src="https://evil.example/track.png"><img src="data:image/png;base64,AAAA"><img srcset="https://evil.example/x.png 2x" src="ok.png"><img src="\\\\evil.example\\x.png"><img src="ok%20name.png">
<div class="home-liquid-card anchored-popover is-open btn btn-primary" id="paper-body" hidden>styled like the site</div><span class="ltx_text home-liquid-card">mixed</span><a id="navIsland" class="nav-link" href="#navIsland">clobber</a>
<div class="ltx_listing_data"><a href="data:text/plain;base64,QUJD">QUJDREVPWA==</a></div><template><p class="ltx_p">tpl</p></template>
<span title="a > b">gt</span></p><p></p><p id="S1" class="ltx_p">Last.</p></article>"""

HOSTILE_PAGE = f"<html><head><base href='https://evil.example/'></head><body><nav>chrome</nav>{HOSTILE_ARTICLE}</body></html>"


def annotation_entry(paper_id="2611.00001", version="v2", mirrorable=True):
    return {
        "paper_id": paper_id,
        "version": version,
        "title": "A Sample Paper",
        "html_url": f"https://arxiv.org/html/{paper_id}{version}",
        "html_file": f"{paper_id}{version}.html.gz" if mirrorable else "",
        "license": {
            "key": "cc-by-4-0" if mirrorable else "arxiv-org-perpetual-non-exclusive-license",
            "name": "CC BY 4.0" if mirrorable else "arXiv.org perpetual non-exclusive license",
            "url": "https://creativecommons.org/licenses/by/4.0/" if mirrorable else "",
            "allow_full_text": mirrorable,
        },
        "overview_zh": "这篇论文研究了缓存。",
        "reading_path_zh": ["先看 [2] 的问题，再看 [1] 的方法。"],
        "terms": [{"term": "cache", "zh": "缓存"}],
        "prompt_blocks": [0, 1, 2],
        "paragraph_count": 3,
        "highlights": [
            {
                "n": 1,
                "block": 0,
                "block_id": "S1.p1",
                "start": 0,
                "end": 16,
                "quote": "We study cache",
                "quote_text": "We study caches",
                "category": "idea",
                "category_zh": "核心思路",
                "title_zh": "思路",
                "note_zh": "这是第一条批注。",
                "section": "1 Introduction",
            },
            {
                "n": 2,
                "block": 2,
                "block_id": "S2.p1",
                "start": 0,
                "end": 18,
                "quote": "It works within 9%",
                "quote_text": "It works within 9%.",
                "category": "evidence",
                "category_zh": "实验证据",
                "title_zh": "证据",
                "note_zh": "这是第二条批注。",
                "section": "2 Evaluation",
            },
        ],
    }


def annotation_day(run_date=RUN_DATE, papers=None):
    return {
        "schema_version": 1,
        "run_date": run_date,
        "papers": papers if papers is not None else [annotation_entry()],
    }


def gzipped(text):
    return gzip.compress(text.encode("utf-8"), mtime=0)


class ReaderCase(unittest.TestCase):
    def setUp(self):
        paper_reader.clear_paper_reader_caches()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.papers_dir = Path(directory.name) / "papers"
        patcher = patch.object(paper_reader, "PAPERS_DIR", self.papers_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def day(self, papers=None, run_date=RUN_DATE):
        return annotation_day(run_date, papers)


class BlockReader(HTMLParser):
    """Re-derives paragraph text from the sanitized markup the way the reader script does."""

    VOID = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
    SKIP_TAGS = {"script", "style", "noscript", "template", "annotation", "annotation-xml"}
    SKIP_CLASSES = {"ltx_note", "ltx_pubnotes"}
    EXCLUDE_TAGS = {"nav", "footer"}
    EXCLUDE_CLASSES = {
        "ltx_bibliography",
        "ltx_TOC",
        "ltx_listing_data",
        "ltx_page_footer",
        "ltx_page_logo",
        "ltx_page_navbar",
        "ltx_page_usage",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.blocks = []
        self.current = None
        self.depth = 0

    def hidden(self):
        return any(skip or math for (_, _, skip, _, math) in self.stack)

    def handle_starttag(self, tag, attrs):
        attributes = {name.lower(): value or "" for name, value in attrs}
        classes = frozenset(attributes.get("class", "").split())
        skip = tag in self.SKIP_TAGS or bool(classes & self.SKIP_CLASSES) or "hidden" in attributes
        excluded = tag in self.EXCLUDE_TAGS or bool(classes & self.EXCLUDE_CLASSES)
        if tag == "math" and self.current is not None and not self.hidden():
            self.current.append("\ufffc")
        if tag in self.VOID:
            if tag == "br" and self.current is not None and not self.hidden():
                self.current.append(" ")
            return
        self.stack.append((tag, classes, skip, excluded, tag == "math"))
        if (
            self.current is None
            and not skip
            and not excluded
            and (tag in ("p", "figcaption") or "ltx_p" in classes)
        ):
            self.current = []
            self.depth = len(self.stack)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] != tag:
                continue
            for _ in reversed(self.stack[index:]):
                if self.current is not None and len(self.stack) == self.depth:
                    self.blocks.append("".join(self.current))
                    self.current = None
                self.stack.pop()
            return

    def handle_data(self, data):
        if self.current is not None and not self.hidden():
            self.current.append(data)


def sanitized_blocks(html):
    reader = BlockReader()
    reader.feed(html)
    reader.close()
    return [" ".join(block.split()).strip() for block in reader.blocks]


class SanitizerTests(unittest.TestCase):
    def test_diagram_outlines_and_transforms_remain_without_external_paint_or_styles(self):
        html = """<article class="ltx_document"><svg viewBox="0 0 20 20">
            <g transform="translate(1 2)"><path d="M0 0 L1 2" style="fill:none; position:fixed"
            stroke="url(https://evil.example/x)"></path></g>
            <foreignObject width="14" height="8"><span class="ltx_text">GPU 1</span></foreignObject>
            </svg></article>"""
        body = paper_reader.sanitize_paper_page(html, PAPER_URL)
        self.assertIn('fill="none"', body)
        self.assertIn('transform="translate(1 2)"', body)
        self.assertIn("GPU 1", body)
        self.assertNotIn("style=", body)
        self.assertNotIn("evil.example", body)

    def setUp(self):
        self.body = paper_reader.sanitize_paper_page(PAPER_PAGE, PAPER_URL)

    def test_only_the_article_surives_with_prefixed_ids(self):
        for chrome in (
            "<nav",
            "<footer",
            "ltx_page_logo",
            "ltx_TOC",
            "License:",
            "latexml.css",
            "chrome.js",
            "<style",
            "ltx_page_usage",
            "onload",
        ):
            self.assertNotIn(chrome, self.body)
        self.assertTrue(self.body.lstrip().startswith('<h1 class="ltx_title ltx_title_document">'))
        self.assertIn('<section id="pr-S1" class="ltx_section">', self.body)
        self.assertIn('<p id="pr-S1.p1" class="ltx_p">', self.body)
        self.assertNotIn('id="S1"', self.body)

    def test_links_stay_inside_the_article_or_open_safely_elsewhere(self):
        self.assertIn('<a href="#pr-S2" class="ltx_ref"', self.body)
        internal = self.body[
            self.body.index('<a href="#pr-S2"') : self.body.index(
                "</a>", self.body.index('<a href="#pr-S2"')
            )
        ]
        self.assertNotIn("target=", internal)
        self.assertNotIn("rel=", internal)
        external = self.body[
            self.body.index('<a href="https://github.com/example/project"') : self.body.index(
                "</a>", self.body.index("github.com/example/project")
            )
        ]
        self.assertIn('target="_blank"', external)
        self.assertIn('rel="noopener noreferrer"', external)
        self.assertNotIn("<base", self.body)

    def test_math_keeps_its_structure_and_drops_the_latex_annotation(self):
        self.assertIn('<math alttext="\\times" display="inline">', self.body)
        self.assertIn("<semantics><mo>×</mo></semantics></math>", self.body)
        self.assertNotIn("<annotation", self.body)
        self.assertNotIn("x-tex", self.body)

    def test_images_come_from_the_paper_directory_and_load_lazily_without_a_referrer(self):
        converted = self.body[
            self.body.index("<img") : self.body.index(">", self.body.index("<img")) + 1
        ]
        self.assertIn('src="https://arxiv.org/html/2611.00001v2/fig.svg"', converted)
        self.assertIn('class="ltx_centering ltx_graphics"', converted)
        self.assertIn('width="300"', converted)
        self.assertIn('alt="Refer to caption"', converted)
        self.assertIn('loading="lazy"', converted)
        self.assertIn('decoding="async"', converted)
        self.assertIn('referrerpolicy="no-referrer"', converted)
        self.assertNotIn("aspect-ratio", converted)
        self.assertIn('src="https://arxiv.org/html/2611.00001v2/x1.png"', self.body)
        self.assertIn('alt="Plot"', self.body)
        self.assertEqual(self.body.count("<img"), 2)

    def test_footnotes_captions_and_bibliography_are_kept_for_the_reader(self):
        self.assertIn('<span class="ltx_note ltx_role_footnote">', self.body)
        self.assertIn("A footnote.", self.body)
        self.assertIn('Figure 1: <span class="ltx_text">The sample system.</span>', self.body)
        self.assertIn('<section id="pr-bib" class="ltx_bibliography">', self.body)
        self.assertNotIn("aGlkZGVu", self.body)
        self.assertIn("x = 1", self.body)
        self.assertIn("<br>Second line.", self.body)

    def test_paragraph_text_follows_the_rule_the_annotations_are_offset_against(self):
        self.assertEqual(
            sanitized_blocks(self.body),
            [
                "We study caches with 2\ufffc the bandwidth. See §2 and the code. Second line.",
                "Figure 1: The sample system.",
                "It works within 9%.",
            ],
        )

    def test_hostile_markup_is_neutralized(self):
        body = paper_reader.sanitize_paper_page(HOSTILE_PAGE, PAPER_URL)
        for danger in (
            "<script",
            "<style",
            "<iframe",
            "<form",
            "<input",
            "<button",
            "<video",
            "<base",
            "<nav",
            "<template",
            "<object",
            "onclick",
            "onerror",
            "onload",
            "style=",
            "srcset",
            "javascript:",
            "data:",
            "http:",
            "<annotation",
            "x-tex",
            "home-liquid-card",
            "btn-primary",
            "anchored-popover",
            "nav-link",
            'id="paper-body"',
            'id="navIsland"',
            'href="#navIsland"',
            "evil.example/track.png",
            "evil.example\\x.png",
            "fallback",
            "QUJDREVPWA==",
            "tpl",
            "user:pw",
        ):
            self.assertNotIn(danger, body)
        # Text that carried the hostile markup stays readable, as text.
        for text in (
            "Hi",
            "js",
            "in",
            "rel-abs",
            "http",
            "creds",
            "mixed",
            "clobber",
            "z",
            "svga",
            "gt",
        ):
            self.assertIn(text, body)
        self.assertIn('class="ltx_text"', body)
        self.assertIn('id="pr-paper-body"', body)
        self.assertIn('hidden=""', body)
        self.assertIn('<a href="#pr-S1">in</a>', body)
        self.assertIn('<use href="#pr-g1"></use>', body)
        self.assertIn('src="https://arxiv.org/html/2611.00001v2/a.svg"', body)
        self.assertIn('src="https://arxiv.org/html/2611.00001v2/ok.png"', body)
        self.assertIn('src="https://arxiv.org/html/2611.00001v2/ok%20name.png"', body)
        self.assertIn('src="https://arxiv.org/html/2611.00001v2/x.png"', body)
        self.assertIn('href="https://evil.example"', body)
        self.assertNotIn("<p></p>", body)
        self.assertNotIn("<svg></svg>", body)

    def test_pages_that_are_not_this_papers_arxiv_address_are_rejected(self):
        for url in (
            "",
            "http://arxiv.org/html/2611.00001v2",
            "https://evil.example/html/2611.00001v2",
            "https://arxiv.org/html/2611.00001",
            "https://arxiv.org/abs/2611.00001v2",
        ):
            self.assertEqual(paper_reader.sanitize_paper_page(PAPER_PAGE, url), "")

    def test_paper_ids_are_normalized_or_rejected(self):
        self.assertEqual(paper_reader.normalize_paper_id("2611.29173v1"), "2611.29173")
        self.assertEqual(
            paper_reader.normalize_paper_id("https://arxiv.org/abs/2611.00001v3/"), "2611.00001"
        )
        self.assertEqual(paper_reader.normalize_paper_id("cs/0112017v2"), "cs/0112017")
        self.assertEqual(paper_reader.normalize_paper_id("CS/0112017"), "cs/0112017")
        for value in (
            "javascript:alert(1)",
            "../etc/passwd",
            "2611.29173a",
            "2611.2917312",
            "",
            None,
            "owner/repo",
        ):
            self.assertEqual(paper_reader.normalize_paper_id(value), "")


class AnnotationDayTests(ReaderCase):
    def test_a_fetched_day_is_stored_and_not_fetched_again(self):
        fetcher = patch("app.paper_reader.fetch_annotation_day", return_value=self.day())
        with fetcher as mock:
            first = paper_reader.load_annotation_day(RUN_DATE)
            second = paper_reader.load_annotation_day(RUN_DATE)
        self.assertEqual(mock.call_count, 1)
        self.assertEqual(first, second)
        self.assertEqual(mock.call_args, ((RUN_DATE,), {}))
        stored = (self.papers_dir / f"{RUN_DATE}.json").read_text(encoding="utf-8")
        self.assertIn("这是第一条批注", stored)

    def test_a_missing_day_is_remembered_briefly_then_asked_for_again(self):
        now = time.time()
        fetcher = patch("app.paper_reader.fetch_annotation_day", return_value=None)
        with fetcher as mock:
            self.assertIsNone(paper_reader.load_annotation_day(RUN_DATE, now=now))
            self.assertIsNone(paper_reader.load_annotation_day(RUN_DATE, now=now + 60))
            self.assertEqual(mock.call_count, 1)
            self.assertIsNone(
                paper_reader.load_annotation_day(
                    RUN_DATE, now=now + paper_reader.DAY_RETRY_SECONDS + 1
                )
            )
        self.assertEqual(mock.call_count, 2)
        self.assertFalse((self.papers_dir / f"{RUN_DATE}.json").exists())

    def test_a_network_failure_falls_back_to_the_stored_copy(self):
        paper_reader._write_bytes(
            self.papers_dir / f"{RUN_DATE}.json",
            json_bytes(
                {
                    "run_date": RUN_DATE,
                    "papers": [
                        {
                            "paper_id": "2611.00009",
                            "highlights": [
                                {"start": 0, "end": 5, "quote": "abcde", "note_zh": "批注"}
                            ],
                        }
                    ],
                }
            ),
        )
        with patch(
            "app.paper_reader.fetch_annotation_day", side_effect=OSError("connection reset")
        ) as mock:
            day = paper_reader.load_annotation_day(RUN_DATE)
        self.assertEqual(mock.call_count, 1)
        self.assertEqual([paper["paper_id"] for paper in day["papers"]], ["2611.00009"])

    def test_a_day_that_does_not_match_its_date_is_never_stored(self):
        wrong = annotation_day("2026-11-23")
        for remote in (wrong, {"run_date": RUN_DATE, "papers": "none"}, {"run_date": RUN_DATE}):
            with self.subTest(remote=remote):
                with patch("app.paper_reader.fetch_annotation_day", return_value=remote):
                    self.assertIsNone(paper_reader.load_annotation_day(RUN_DATE))
        self.assertFalse((self.papers_dir / f"{RUN_DATE}.json").exists())
        self.assertFalse((self.papers_dir / "2026-11-23.json").exists())

    def test_days_older_than_the_window_are_only_read_from_storage(self):
        paper_reader._write_bytes(
            self.papers_dir / "2026-01-01.json", json_bytes(annotation_day("2026-01-01"))
        )
        with patch("app.paper_reader.fetch_annotation_day") as mock:
            old = paper_reader.load_annotation_day("2026-01-01")
            self.assertIsNone(paper_reader.load_annotation_day("2025-12-31"))
        self.assertEqual(mock.call_count, 0)
        self.assertEqual(old["run_date"], "2026-01-01")
        self.assertIsNone(paper_reader.load_annotation_day("not-a-date"))
        self.assertIsNone(paper_reader.load_annotation_day(""))

    def test_annotations_are_validated_before_use(self):
        raw = annotation_entry()
        raw["highlights"] = [
            annotation_entry()["highlights"][0],
            {
                **annotation_entry()["highlights"][1],
                "category": "made-up",
                "title_zh": "",
                "note_zh": "x" * 9000,
            },
            {**annotation_entry()["highlights"][0], "start": 40, "end": 3},
            {**annotation_entry()["highlights"][0], "note_zh": "   "},
            {**annotation_entry()["highlights"][0], "start": "many"},
            "junk",
        ]
        raw["license"]["url"] = "https://evil.example/license"
        raw["title"] = "<script>alert(1)</script>"
        with patch("app.paper_reader.fetch_annotation_day", return_value=self.day([raw])):
            entry = paper_reader.find_paper_annotations(
                RUN_DATE, "https://arxiv.org/abs/2611.00001v2"
            )
        self.assertEqual(len(entry["highlights"]), 3)
        self.assertEqual(entry["highlights"][1]["category"], "method")
        self.assertEqual(entry["highlights"][1]["category_zh"], "方法细节")
        self.assertEqual(entry["highlights"][1]["title_zh"], "方法细节")
        self.assertEqual(len(entry["highlights"][1]["note_zh"]), 4000)
        self.assertEqual(entry["highlights"][2]["start"], 0)
        self.assertEqual([highlight["n"] for highlight in entry["highlights"]], [1, 2, 3])
        self.assertEqual(entry["license"]["url"], "")
        self.assertEqual(entry["title"], "<script>alert(1)</script>")
        self.assertEqual(entry["abs_url"], "https://arxiv.org/abs/2611.00001v2")
        self.assertEqual(entry["pdf_url"], "https://arxiv.org/pdf/2611.00001v2")
        self.assertEqual(entry["html_url"], PAPER_URL)
        self.assertEqual(entry["html_file"], PAPER_FILE)

    def test_the_page_file_must_be_the_one_this_paper_implies(self):
        for paper_id, version, html_file, kept in (
            ("2611.00001", "v2", "../../etc/passwd.html.gz", ""),
            ("2611.00001", "v2", "2611.00009v2.html.gz", ""),
            ("2611.00001", "v2", "2611.00001v2.html.gz", PAPER_FILE),
            # The version may come from the page address when the field itself is missing.
            ("2611.00001", "", "2611.00001v2.html.gz", PAPER_FILE),
            # But it never disagrees with the page address.
            ("2611.00001", "v3", "2611.00001v2.html.gz", ""),
        ):
            with self.subTest(html_file=html_file, version=version):
                entry = paper_reader.sanitize_annotations(
                    {**annotation_entry(), "version": version, "html_file": html_file}, paper_id
                )
                self.assertEqual(entry["html_file"], kept)

    def test_a_license_that_forbids_mirroring_removes_the_page_even_when_a_file_is_named(self):
        entry = paper_reader.sanitize_annotations(
            {**annotation_entry(mirrorable=False), "html_file": PAPER_FILE}, "2611.00001"
        )
        self.assertEqual(entry["html_file"], "")
        self.assertFalse(paper_reader.is_mirrorable(entry))

    def test_papers_without_annotations_and_bad_ids_have_nothing(self):
        with patch("app.paper_reader.fetch_annotation_day", return_value=self.day()):
            self.assertIsNone(paper_reader.find_paper_annotations(RUN_DATE, "2611.00009"))
            self.assertIsNone(paper_reader.find_paper_annotations(RUN_DATE, "owner/repo"))
            self.assertIsNone(paper_reader.find_paper_annotations(RUN_DATE, "2611.0000"))
            self.assertEqual(
                paper_reader.find_paper_annotations(RUN_DATE, "2611.00001")["paper_id"],
                "2611.00001",
            )

    def test_annotations_without_a_single_valid_highlight_are_ignored(self):
        raw = annotation_entry()
        raw["highlights"] = []
        with patch("app.paper_reader.fetch_annotation_day", return_value=self.day([raw])):
            self.assertIsNone(paper_reader.find_paper_annotations(RUN_DATE, "2611.00001"))


def json_bytes(payload):
    import json

    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class PageDownloadTests(unittest.TestCase):
    def test_the_published_page_is_downloaded_from_the_pages_site_and_decompressed(self):
        with patch("app.paper_reader.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = gzipped(PAPER_PAGE)
            page = paper_reader.fetch_paper_page(PAPER_FILE)
        self.assertEqual(page, PAPER_PAGE)
        request = urlopen.call_args.args[0]
        self.assertEqual(
            request.full_url, f"{paper_reader.DEFAULT_DAILY_BASE_URL}/papers/html/{PAPER_FILE}"
        )
        self.assertEqual(request.get_header("User-agent"), "foreverhyx-homepage/1.0")


class PaperBodyTests(ReaderCase):
    def setUp(self):
        super().setUp()
        patcher = patch("app.paper_reader.fetch_paper_page", return_value=PAPER_PAGE)
        self.page_fetcher = patcher.start()
        self.addCleanup(patcher.stop)

    def annotations(self, mirrorable=True):
        return paper_reader.sanitize_annotations(
            annotation_entry(mirrorable=mirrorable), "2611.00001"
        )

    def test_the_page_is_fetched_once_sanitized_and_stored(self):
        body = paper_reader.load_paper_body(self.annotations())
        self.assertEqual(self.page_fetcher.call_args, ((PAPER_FILE,), {}))
        self.assertIn('<p id="pr-S1.p1" class="ltx_p">', body)
        self.assertNotIn("<nav", body)
        stored = self.papers_dir / "body" / f"2611.00001v2.r{paper_reader.SANITIZER_VERSION}.html"
        self.assertEqual(stored.read_text(encoding="utf-8"), body)
        self.assertEqual(paper_reader.load_paper_body(self.annotations()), body)
        self.assertEqual(self.page_fetcher.call_count, 1)

    def test_a_page_that_is_not_gzip_or_has_no_article_fails_instead_of_rendering(self):
        with patch("app.paper_reader.fetch_paper_page", side_effect=OSError("bad gzip")) as fetch:
            with self.assertRaises(OSError):
                paper_reader.load_paper_body(self.annotations())
        fetch.assert_called_once_with(PAPER_FILE)
        for page in (
            "<html><body>no article</body></html>",
            "",
            "y" * (paper_reader.MAX_PAGE_BYTES + 1),
        ):
            with self.subTest(page=page[:24]):
                with patch("app.paper_reader.fetch_paper_page", return_value=page):
                    with self.assertRaises(ValueError):
                        paper_reader.load_paper_body(self.annotations())
        self.assertFalse((self.papers_dir / "body").exists())

    def test_mirrorable_papers_resolve_to_the_reader(self):
        reader = paper_reader.resolve_paper_reader(
            {"id": "2611.00001", "item_type": "paper"}, RUN_DATE, fetcher=lambda date: self.day()
        )
        self.assertTrue(reader["mirror"])
        self.assertFalse(reader["body_pending"])
        self.assertIn('<p id="pr-S1.p1" class="ltx_p">', reader["body_html"])
        self.assertEqual(reader["annotations"]["paper_id"], "2611.00001")

    def test_papers_whose_license_forbids_mirroring_resolve_to_the_guide(self):
        reader = paper_reader.resolve_paper_reader(
            {"id": "2611.00001", "item_type": "paper"},
            RUN_DATE,
            fetcher=lambda date: self.day([annotation_entry(mirrorable=False)]),
        )
        self.assertFalse(reader["mirror"])
        self.assertFalse(reader["body_pending"])
        self.assertEqual(self.page_fetcher.call_count, 0)
        guide = paper_reader.build_annotation_guide(reader, {"id": "2611.00001"})
        self.assertEqual(guide["count"], 2)
        self.assertEqual(guide["license_name"], "arXiv.org perpetual non-exclusive license")
        self.assertEqual(guide["highlights"][1]["note_zh"], "这是第二条批注。")
        self.assertFalse(guide["full_text_pending"])

    def test_a_page_that_cannot_be_fetched_yet_resolves_to_the_guide_and_is_prefetched(self):
        self.page_fetcher.side_effect = OSError("timed out")
        reader = paper_reader.resolve_paper_reader(
            {"id": "2611.00001", "item_type": "paper"}, RUN_DATE, fetcher=lambda date: self.day()
        )
        self.assertFalse(reader["mirror"])
        self.assertTrue(reader["body_pending"])
        self.page_fetcher.side_effect = None
        paper_reader.prefetch_paper_body(reader)
        self.assertTrue(
            (
                self.papers_dir / "body" / f"2611.00001v2.r{paper_reader.SANITIZER_VERSION}.html"
            ).exists()
        )
        settled = paper_reader.resolve_paper_reader(
            {"id": "2611.00001", "item_type": "paper"}, RUN_DATE, fetcher=lambda date: self.day()
        )
        self.assertTrue(settled["mirror"])

    def test_prefetch_only_applies_to_pending_mirrorable_papers(self):
        guide = {
            "annotations": self.annotations(mirrorable=False),
            "mirror": False,
            "body_pending": False,
        }
        paper_reader.prefetch_paper_body(guide)
        paper_reader.prefetch_paper_body({})
        self.assertEqual(self.page_fetcher.call_count, 0)

    def test_repositories_and_invalid_ids_resolve_to_nothing(self):
        def fetch(date):
            return self.day()

        for item in (
            {"id": "owner/repo", "item_type": "repository"},
            {"id": "2611.00001", "item_type": "repository"},
            {"id": "junk", "item_type": "paper"},
        ):
            with self.subTest(item=item):
                self.assertIsNone(paper_reader.resolve_paper_reader(item, RUN_DATE, fetcher=fetch))

    def test_the_days_mirrorable_papers_are_warmed_once(self):
        items = [
            {"id": "2611.00001", "item_type": "paper"},
            {"id": "2611.00001", "item_type": "paper"},
            {"id": "owner/repo", "item_type": "repository"},
        ]
        with patch("app.paper_reader._read_day_file", return_value=self.day()):
            first = paper_reader.warm_daily_paper_bodies(RUN_DATE, items)
            second = paper_reader.warm_daily_paper_bodies(RUN_DATE, items)
        self.assertEqual(first, {"loaded": 1, "failed": 0, "already": 0})
        self.assertEqual(second, {"loaded": 0, "failed": 0, "already": 0})
        self.assertEqual(self.page_fetcher.call_count, 1)
        self.assertTrue(paper_reader.needs_warm_up("2026-11-23"))
        self.assertFalse(paper_reader.needs_warm_up(RUN_DATE))
        self.assertFalse(paper_reader.needs_warm_up("bad-date"))

    def test_a_warm_up_that_fails_is_reported_and_does_not_block_the_rest(self):
        items = [
            {"id": "2611.00001", "item_type": "paper"},
            {"id": "2611.00002", "item_type": "paper"},
        ]
        day = self.day([annotation_entry("2611.00001"), annotation_entry("2611.00002")])
        with patch("app.paper_reader._read_day_file", return_value=day):
            with patch(
                "app.paper_reader.load_paper_body", side_effect=[OSError("slow"), "<p>second</p>"]
            ):
                result = paper_reader.warm_daily_paper_bodies(RUN_DATE, items)
        self.assertEqual(result, {"loaded": 1, "failed": 1, "already": 0})


class ItemNormalizationTests(unittest.TestCase):
    def test_reader_archive_survives_rollover_and_ignores_stale_replacements(self):
        from app.daily import _preserve_reader_issue, archived_reader_item

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            row = {
                "paper_id": "2611.00001",
                "title": "Paper",
                "url": "https://arxiv.org/abs/2611.00001v2",
            }
            draft = {"run_date": RUN_DATE, "recommendations": [row]}
            metadata = {**annotation_entry(), "version": "v2", "schema": 2, "mirror": False}
            full = {**draft, "recommendations": [{**row, "paper_reader": metadata}]}
            _preserve_reader_issue(full, folder)
            self.assertEqual(_preserve_reader_issue(draft, folder), full)
            slug = RUN_DATE + "-2611-00001"
            saved = archived_reader_item(RUN_DATE, slug, folder)
            self.assertEqual(saved["paper_reader"]["highlight_count"], 2)
            self.assertIsNone(archived_reader_item("../" + RUN_DATE, slug, folder))
            self.assertIsNone(archived_reader_item(RUN_DATE, slug + "-wrong", folder))
            with (
                patch.object(pages, "_build_daily_payload", return_value={"items": []}),
                patch.object(pages, "archived_reader_item", return_value=saved),
            ):
                self.assertEqual(pages._daily_item_for_article_slug(slug), (saved, RUN_DATE))

    def test_reader_metadata_is_passed_through_as_plain_data(self):
        metadata = {
            "run_date": RUN_DATE,
            "html_url": "https://arxiv.org/html/2611.29173v1",
            "license_key": "cc-by-4-0",
            "license_name": "CC BY 4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "allow_full_text": True,
            "highlight_count": 21,
            "reader_url": "https://foreverhyx.top/daily/articles/2026-11-24-2611-29173",
        }
        normalized = _normalize_item(
            {
                "paper_id": "2611.29173",
                "item_type": "paper",
                "title": "T",
                "paper_reader": metadata,
            },
            {},
            "",
            RUN_DATE,
        )
        self.assertEqual(normalized["paper_reader"], metadata)

    def test_unsafe_or_missing_reader_metadata_is_dropped_or_blanked(self):
        self.assertEqual(
            _normalize_item({"paper_id": "2611.29173", "title": "T"}, {}, "", RUN_DATE)[
                "paper_reader"
            ],
            {},
        )
        self.assertEqual(
            _normalize_item(
                {"paper_id": "2611.29173", "title": "T", "paper_reader": "junk"}, {}, "", RUN_DATE
            )["paper_reader"],
            {},
        )
        hostile = {
            "run_date": "2026-11-24'; drop table",
            "html_url": "javascript:alert(1)",
            "license_key": "cc by 4><script>",
            "license_name": "CC\nBY  4.0",
            "license_url": "http://creativecommons.org/licenses/by/4.0/",
            "allow_full_text": "yes",
            "highlight_count": 99999,
            "reader_url": 'https://foreverhyx.top/daily/articles/x" onmouseover="alert(1)',
        }
        self.assertEqual(
            _normalize_item(
                {"paper_id": "2611.29173", "title": "T", "paper_reader": hostile}, {}, "", RUN_DATE
            )["paper_reader"],
            {
                "run_date": "2026-11-24",
                "html_url": "",
                "license_key": "ccby4script",
                "license_name": "CC BY 4.0",
                "license_url": "http://creativecommons.org/licenses/by/4.0/",
                "allow_full_text": False,
                "highlight_count": 0,
                "reader_url": 'https://foreverhyx.top/daily/articles/x"onmouseover="alert(1)',
            },
        )


class ArticleRouteTests(ReaderCase):
    def setUp(self):
        super().setUp()
        self.item = _normalize_item(
            {
                "paper_id": "2611.00001",
                "item_type": "paper",
                "title": "A Sample Paper",
                "abstract": "We study caches.",
                "authors": ["A. Author", "B. Builder"],
                "categories": ["cs.AR"],
                "url": "https://arxiv.org/abs/2611.00001v2",
                "pdf_url": "https://arxiv.org/pdf/2611.00001v2",
            },
            {},
            "",
            RUN_DATE,
        )
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        article_path = Path(directory.name) / "article.md"
        article_path.write_text(
            "# A Sample Paper\n\n**date**: 2026-11-24\n\nThe generated quick-read brief.\n",
            encoding="utf-8",
        )
        for target, replacement in (
            ("app.routers.pages._daily_item_for_article_slug", lambda slug: (self.item, RUN_DATE)),
            (
                "app.routers.pages.ensure_daily_article_markdown",
                lambda *args, **kwargs: article_path,
            ),
            (
                "app.routers.pages._build_daily_payload",
                lambda *args, **kwargs: {
                    "run_date": RUN_DATE,
                    "selected_date": RUN_DATE,
                    "items": [self.item],
                },
            ),
        ):
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def get(self, slug="2026-11-24-2611-00001"):
        return TestClient(app).get(f"/daily/articles/{slug}")

    def test_archived_article_without_notes_still_loads_canonical_html(self):
        with patch("app.paper_reader.fetch_annotation_day") as fetch:
            response = self.get()
        fetch.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertIn(f'data-source="{PAPER_URL}"', response.text)
        self.assertIn("We study caches.", response.text)
        self.assertNotIn("The generated quick-read brief.", response.text)
        self.assertNotIn('id="readerFocusToggle"', response.text)

    def test_inline_notes_are_version_pinned_and_never_fetch_a_day(self):
        raw = annotation_entry(mirrorable=False)
        raw.update(schema=2, version="v2", mirror=False, html_url="https://evil.example")
        self.item["paper_reader"] = raw
        with (
            patch("app.paper_reader.fetch_annotation_day") as day,
            patch("app.paper_reader.fetch_paper_page") as page,
        ):
            response = self.get()
            self.assertIn("这是第二条批注。", response.text)
            self.assertIn("关键技术", response.text)
            self.assertNotIn("evil.example", response.text)
            self.assertIn(f'data-source="{PAPER_URL}"', response.text)
            raw["version"] = "v3"
            self.assertNotIn("这是第二条批注。", self.get().text)
        day.assert_not_called()
        page.assert_not_called()

    def test_non_mirrored_papers_get_the_same_reader_and_both_side_cards(self):
        day = self.day([annotation_entry(mirrorable=False)])
        with (
            patch("app.paper_reader._read_day_file", return_value=day),
            patch("app.paper_reader.fetch_paper_page") as page,
        ):
            response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="readerToc"', response.text)
        self.assertIn("这篇论文研究了缓存。", response.text)
        self.assertIn("<dt>cache</dt><dd>缓存</dd>", response.text)
        self.assertIn('data-category="evidence"', response.text)
        self.assertIn("这是第二条批注。", response.text)
        self.assertIn(f'data-source="{PAPER_URL}"', response.text)
        self.assertEqual(response.text.count("<aside "), 1)
        rail = response.text.split('<aside class="reader-rail"', 1)[1].split("</aside>", 1)[0]
        self.assertLess(rail.index('id="readerToc"'), rail.index('id="readerSummary"'))
        self.assertLess(
            response.text.index('id="paperBody"'), response.text.index('id="readerRailRight"')
        )
        self.assertNotIn("readerRailLeft", response.text)
        self.assertNotIn("The generated quick-read brief.", response.text)
        page.assert_not_called()

    def test_annotations_are_rendered_as_text_never_as_markup(self):
        raw = annotation_entry(mirrorable=False)
        raw["overview_zh"] = "<img src=x onerror=\"fetch('/api/files')\">"
        raw["highlights"][0]["note_zh"] = "<script>alert(1)</script>"
        raw["highlights"][0]["quote_text"] = '<a href="javascript:alert(1)">x</a>'
        with patch("app.paper_reader._read_day_file", return_value=self.day([raw])):
            response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("<script>alert(1)</script>", response.text)
        self.assertNotIn("<img src=x", response.text)
        self.assertNotIn('href="javascript:', response.text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", response.text)

    def test_mirrorable_annotations_render_the_reader(self):
        with (
            patch("app.paper_reader._read_day_file", return_value=self.day()),
            patch("app.paper_reader.fetch_paper_page", return_value=PAPER_PAGE),
        ):
            self.get()
            response = self.get()
        self.assertEqual(response.status_code, 200)
        html = response.text
        self.assertIn('class="prose reader-paper" id="paperBody"', html)
        self.assertIn('id="pr-S1.p1"', html)
        self.assertIn('id="readerSummary"', html)
        self.assertIn('id="readerNoteCount">2 处批注<', html)
        self.assertIn("这是第一条批注。", html)
        self.assertNotIn('id="annotationGuide"', html)
        self.assertNotIn("The generated quick-read brief.", html)
        self.assertEqual(response.headers["cache-control"], "private, max-age=300")
        self.assertIn('<meta name="robots" content="noindex,follow">', html)
        self.assertIn("css/paper-reader.min.css", html)
        self.assertIn("js/components/paper-reader.min.js", html)

    def test_the_reader_header_carries_the_paper_and_its_license(self):
        with (
            patch("app.paper_reader._read_day_file", return_value=self.day()),
            patch("app.paper_reader.fetch_paper_page", return_value=PAPER_PAGE),
        ):
            self.get()
            html = self.get().text
        self.assertIn("A Sample Paper | Yixun Hong", html)
        self.assertIn("A. Author, B. Builder", html)
        self.assertIn(RUN_DATE, html)
        self.assertIn('href="https://arxiv.org/pdf/2611.00001v2"', html)
        self.assertIn(f'href="/daily?date={RUN_DATE}"', html)
        self.assertIn(">许可：CC BY 4.0</a>", html)
        self.assertIn('href="https://creativecommons.org/licenses/by/4.0/"', html)
        self.assertIn("cs.AR", html)

    def test_the_reader_loads_only_this_site_and_arxiv_images(self):
        with (
            patch("app.paper_reader._read_day_file", return_value=self.day()),
            patch("app.paper_reader.fetch_paper_page", return_value=PAPER_PAGE),
        ):
            self.get()
            html = self.get().text
        scripts = re.findall(r"<script[^>]+src=\"([^\"]+)\"", html)
        self.assertTrue(scripts)
        self.assertTrue(all(src.startswith("/static/") for src in scripts), scripts)
        stylesheets = re.findall(r'<link[^>]+rel="stylesheet"[^>]+href=\"([^\"]+)\"', html)
        self.assertTrue(all(href.startswith("/static/") for href in stylesheets), stylesheets)
        for chrome in (
            "latexml.css",
            "chrome.js",
            "static.arxiv.org",
            "typekit",
            "License: CC BY 4.0",
        ):
            self.assertNotIn(chrome, html)
        self.assertIn('src="https://arxiv.org/html/2611.00001v2/fig.svg"', html)
        self.assertIn('src="https://arxiv.org/html/2611.00001v2/x1.png"', html)
        paper = html[html.index('id="paperBody"') : html.index("</main>")]
        self.assertEqual(paper.count("<img"), 2)
        self.assertEqual(paper.count('loading="lazy"'), 2)
        self.assertEqual(paper.count('referrerpolicy="no-referrer"'), 2)

    def test_inline_record_can_be_warmed_from_a_checked_filename(self):
        raw = annotation_entry(mirrorable=True)
        raw.update(schema=2, version="v2", mirror=True, html_file="../wrong")
        self.item["paper_reader"] = raw
        with patch("app.paper_reader.fetch_paper_page", return_value=PAPER_PAGE) as page:
            first = self.get().text
            self.assertIn(f'data-source="{PAPER_URL}"', first)
            self.assertIn('id="pr-S1.p1"', self.get().text)
        page.assert_called_once_with(PAPER_FILE)

    def test_the_reader_hands_the_notes_to_the_script_as_data(self):
        with (
            patch("app.paper_reader._read_day_file", return_value=self.day()),
            patch("app.paper_reader.fetch_paper_page", return_value=PAPER_PAGE),
        ):
            self.get()
            html = self.get().text
        blob = re.search(
            r'<script type="application/json" id="paperReaderData">(.*?)</script>', html, re.S
        )
        self.assertIsNotNone(blob)
        data = json.loads(blob.group(1))
        self.assertEqual([note["n"] for note in data["highlights"]], [1, 2])
        self.assertEqual(sorted(data["highlights"][0]), sorted(pages._READER_NOTE_FIELDS))
        self.assertEqual(data["highlights"][1]["note_zh"], "这是第二条批注。")
        self.assertIn('data-category="idea"', html)
        self.assertNotIn('data-category="method"', html)

    def test_missing_mirror_falls_back_to_direct_html_without_waiting(self):
        with (
            patch("app.paper_reader._read_day_file", return_value=self.day()),
            patch(
                "app.paper_reader.fetch_paper_page", side_effect=OSError("timed out")
            ) as fetch_page,
        ):
            response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="paperBody"', response.text)
        self.assertIn(f'data-source="{PAPER_URL}"', response.text)
        self.assertNotIn('id="annotationGuide"', response.text)
        fetch_page.assert_called_once_with(PAPER_FILE)

    def test_a_reader_failure_never_hides_the_article(self):
        real = pages.templates.TemplateResponse
        calls = []

        def flaky(request, name, *args, **kwargs):
            if name == "pages/paper_reader.html" and not calls:
                calls.append(name)
                raise RuntimeError("reader exploded")
            return real(request, name, *args, **kwargs)

        with (
            patch("app.paper_reader._read_day_file", return_value=self.day()),
            patch("app.paper_reader.fetch_paper_page", return_value=PAPER_PAGE),
            patch.object(pages.templates, "TemplateResponse", side_effect=flaky),
            self.assertLogs("app.routers.pages", level="ERROR"),
        ):
            response = self.get()
        self.assertEqual(calls, ["pages/paper_reader.html"])
        self.assertEqual(response.status_code, 200)
        self.assertIn("The generated quick-read brief.", response.text)
        self.assertNotIn('id="annotationGuide"', response.text)

    def test_a_missing_article_is_still_a_404(self):
        with patch("app.routers.pages._daily_item_for_article_slug", return_value=(None, "")):
            response = self.get("2026-11-24-2611-99999")
        self.assertEqual(response.status_code, 404)


CSS_SOURCE = (
    Path(__file__).resolve().parents[1]
    / "static"
    / "css"
    / "src"
    / "paper-reader"
    / "paper-reader.css"
)
SITE_STYLESHEET = Path(__file__).resolve().parents[1] / "static" / "css" / "styles.min.css"
READER_SCRIPT = (
    Path(__file__).resolve().parents[1] / "static" / "js" / "components" / "paper-reader.js"
)
READER_TEMPLATE = (
    Path(__file__).resolve().parents[1] / "app" / "templates" / "pages" / "paper_reader.html"
)
CSS_COMMENTS = re.compile(r"/\*.*?\*/", re.S)
# CSS colour keywords; `transparent` and `currentColor` are not colours of the reader's own.
CSS_COLOUR_WORDS = (
    "aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown burlywood cadetblue "
    "chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan darkgoldenrod darkgray darkgreen "
    "darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid darkred darksalmon darkseagreen darkslateblue "
    "darkslategray darkslategrey darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue firebrick "
    "floralwhite forestgreen fuchsia gainsboro ghostwhite gold goldenrod gray green greenyellow grey honeydew hotpink "
    "indianred indigo ivory khaki lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan "
    "lightgoldenrodyellow lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen lightskyblue lightslategray "
    "lightslategrey lightsteelblue lightyellow lime limegreen linen maroon mediumaquamarine mediumblue mediumorchid "
    "mediumpurple mediumseagreen mediumslateblue mediumspringgreen mediumturquoise mediumvioletred midnightblue "
    "mintcream mistyrose moccasin navajowhite navy oldlace olive olivedrab orange orangered orchid palegoldenrod "
    "palegreen paleturquoise palevioletred papayawhip peachpuff peru pink plum powderblue purple rebeccapurple red "
    "rosybrown royalblue saddlebrown salmon sandybrown seagreen seashell sienna silver skyblue slateblue slategray "
    "slategrey snow springgreen steelblue tan teal thistle tomato turquoise violet wheat white whitesmoke yellow "
    "yellowgreen"
).split()


def _colour_literals(css: str) -> list[str]:
    """Every colour in the stylesheet that is not a reference to a design token."""
    body = CSS_COMMENTS.sub("", css)
    found = []
    for match in re.finditer(r"(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(", body):
        if not body[match.end() :].lstrip().startswith("var(--"):
            found.append(body[match.start() : match.start() + 40].strip())
    for match in re.finditer(r"color-mix\([^)]*\)", body):
        if "var(--" not in match.group(0):
            found.append(match.group(0))
    found.extend(re.findall(r"#[0-9a-fA-F]{3,8}\b", body))
    for word in CSS_COLOUR_WORDS:
        if re.search(r"(?<![-\w])" + word + r"(?=\s*[;,)])", body):
            found.append(word)
    return found


class ReaderStyleTests(unittest.TestCase):
    """The reader must look like the site because it is made of the site's own materials."""

    def setUp(self):
        self.css = CSS_SOURCE.read_text(encoding="utf-8")

    def test_reader_styles_use_site_tokens_and_no_colour_of_their_own(self):
        self.assertEqual(_colour_literals(self.css), [])

    def test_reader_styles_blur_nothing_and_skip_content_hiding(self):
        body = CSS_COMMENTS.sub("", self.css)
        for declaration in re.findall(r"(?:-webkit-)?backdrop-filter\s*:\s*([^;]+);", body):
            self.assertEqual(declaration.strip(), "none")
        self.assertNotIn("content-visibility", body)
        self.assertNotIn("will-change", body)

    def test_reader_styles_are_not_loaded_on_other_pages(self):
        # One stylesheet serves every page, so the reader's own styles ship as a page bundle instead.
        self.assertNotIn(".reader-page", SITE_STYLESHEET.read_text(encoding="utf-8"))
        manifest = json.loads((STATIC_DIR / "asset-manifest.json").read_text(encoding="utf-8"))
        self.assertIn("css/paper-reader.min.css", manifest)
        base = (TEMPLATE_DIR / "base.html").read_text(encoding="utf-8")
        self.assertNotIn("paper-reader", base)
        for name in ("home.html", "daily.html", "gallery.html", "publications.html", "resume.html"):
            self.assertNotIn(
                "paper-reader", (TEMPLATE_DIR / "pages" / name).read_text(encoding="utf-8"), name
            )

    def test_highlights_use_home_link_rules_and_do_not_add_number_badges(self):
        for filename in ("50-motion-navigation-admin.css", "90-theme-anniversary.css"):
            styles = (STATIC_DIR / "css" / "src" / filename).read_text(encoding="utf-8")
            self.assertRegex(
                styles, r'\.prose a,\s*(?:\[data-theme="dark"\] )?\.prose mark\.pr-mark'
            )
            self.assertIn(".prose mark.pr-mark:is(:hover, .is-active, :focus-visible)", styles)
        self.assertNotIn(".pr-badge", self.css)
        self.assertNotIn("placeBadges", (STATIC_DIR / "js/components/paper-reader.js").read_text())

    def test_annotations_follow_the_current_link_palette_for_every_category(self):
        for selector in (".pr-note-popover .popover-eyebrow", ".annotation-chip"):
            self.assertRegex(
                self.css, re.escape(selector) + r"\s*\{[^}]*color: var\(--accent-link\);"
            )
        self.assertNotRegex(self.css, r"--accent-(?:vivid|secondary|tertiary|cyan)-")
        self.assertNotIn("[data-category=", self.css)

    def test_annotations_use_spacing_instead_of_section_rules(self):
        self.assertRegex(
            self.css, r"\.pr-note-popover \.news-popover-header\s*\{[^}]*border-bottom: 0;"
        )
        self.assertRegex(
            self.css, r"\.pr-popover-quote\s*\{[^}]*border: 0;[^}]*color: var\(--muted\);"
        )
        for selector in (".reader-hero", ".reader-summary .sidebar-card-title:not(:first-child)"):
            self.assertNotRegex(self.css, re.escape(selector) + r"\s*\{[^}]*border-(?:top|bottom):")


class ReaderMarkupTests(unittest.TestCase):
    def test_the_template_is_built_from_the_sites_material_classes(self):
        template = READER_TEMPLATE.read_text(encoding="utf-8")
        for material in (
            "card home-glass home-content reader-document",
            "card home-liquid-card reader-toc",
            "card home-liquid-card reader-summary",
            'class="home-liquid-warp"',
            'class="home-liquid-body',
            'class="btn btn-primary"',
            "sidebar-card-title",
        ):
            self.assertIn(material, template)
        self.assertIn('{% extends "base.html" %}', template)

    def test_the_popover_is_the_news_popover(self):
        script = READER_SCRIPT.read_text(encoding="utf-8")
        for className in (
            '"anchored-popover card home-liquid-card news-popover pr-note-popover"',
            '"home-liquid-warp"',
            '"home-liquid-body news-popover-surface"',
            '"news-popover-header"',
            '"news-popover-title"',
            '"news-popover-scroll"',
            '"popover-eyebrow"',
            '"popover-close-btn"',
        ):
            self.assertIn(className, script)
        self.assertIn("window.HomepageAnchoredPopover", script)
        self.assertIn("controller.open(", script)
        self.assertNotIn('addEventListener("mouseover"', script)
        self.assertNotIn("backdrop-filter", script)
        self.assertNotIn(
            "innerHTML",
            script.replace("closeButton.innerHTML =", "").replace("inert.innerHTML = raw", ""),
        )

    def test_every_note_field_reaches_the_script_as_text(self):
        # Notes come from a model, so the script only ever writes them with textContent.
        script = READER_SCRIPT.read_text(encoding="utf-8")
        for field in ("note_zh", "title_zh", "category_zh", "quote_text"):
            self.assertIn(f".{field}", script)
        self.assertEqual(script.count("innerHTML"), 2)
        self.assertIn('document.createElement("template")', script)
        self.assertIn("body.replaceChildren(cleanArticle(", script)
        self.assertNotIn("body.innerHTML", script)
        self.assertIn('"\\ufffc"', script)  # the formula placeholder the runner counts


class WarmUpSchedulingTests(unittest.TestCase):
    def setUp(self):
        paper_reader.clear_paper_reader_caches()
        self.addCleanup(paper_reader.clear_paper_reader_caches)
        self.payload = build_daily_payload(
            {
                "run_date": RUN_DATE,
                "recommendations": [
                    {
                        "paper_id": "2611.00001",
                        "item_type": "paper",
                        "title": "A Sample Paper",
                        "abstract": "We study caches.",
                    },
                    {
                        "item_type": "repository",
                        "repository_full_name": "example/runtime-cache",
                        "title": "example/runtime-cache",
                        "abstract": "A cache.",
                    },
                ],
                "section_labels": {},
            }
        )
        patcher = patch("app.routers.pages._build_daily_payload", return_value=self.payload)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_daily_api_and_page_warm_the_days_papers_once(self):
        with (
            patch("app.paper_reader._read_day_file", return_value=None),
            patch(
                "app.paper_reader.warm_daily_paper_bodies",
                wraps=paper_reader.warm_daily_paper_bodies,
            ) as warm,
        ):
            self.assertEqual(TestClient(app).get("/api/site/daily").status_code, 200)
            self.assertEqual(TestClient(app).get("/daily").status_code, 200)
            self.assertEqual(TestClient(app).get("/daily").status_code, 200)
            self.assertEqual(TestClient(app).get("/api/site/daily").status_code, 200)
        warm.assert_called_once()
        self.assertEqual(warm.call_args.args[0], RUN_DATE)
        self.assertEqual(
            [item["id"] for item in warm.call_args.args[1]], ["2611.00001", "example/runtime-cache"]
        )

    def test_nothing_is_scheduled_without_a_background_queue(self):
        paper_reader.schedule_warm_up(None, self.payload)
        self.assertTrue(paper_reader.needs_warm_up(RUN_DATE))
        paper_reader.schedule_warm_up(None, {"run_date": "bad-date"})
        self.assertFalse(paper_reader.needs_warm_up("bad-date"))


if __name__ == "__main__":
    unittest.main()
