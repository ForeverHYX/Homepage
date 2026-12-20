import re
import struct
from pathlib import Path
from unittest import TestCase

from PIL import Image

from app.assets import asset_url
from app.education import parse_education_timeline


ROOT = Path(__file__).resolve().parents[1]
LIGHTFIELD_JS = ROOT / "static" / "js" / "effects" / "lightfield.js"
LIQUID_GLASS_JS = ROOT / "static" / "js" / "effects" / "liquid-glass.js"
SITE_HEADER_JS = ROOT / "static" / "js" / "components" / "site-header.js"
BRAND_THEME_JS = ROOT / "static" / "js" / "src" / "site-header" / "brand-theme.js"
SITE_HEADER_INDEX_JS = ROOT / "static" / "js" / "src" / "site-header" / "index.js"
LOCATION_MAP_JS = ROOT / "static" / "js" / "components" / "location-map.js"
UPLOAD_MANAGER_JS = ROOT / "static" / "js" / "components" / "upload-manager.js"
STYLES_CSS = ROOT / "static" / "css" / "styles.css"
BASE_HTML = ROOT / "app" / "templates" / "base.html"
HOME_HTML = ROOT / "app" / "templates" / "pages" / "home.html"
UPLOAD_HTML = ROOT / "app" / "templates" / "pages" / "upload.html"
GALLERY_HTML = ROOT / "app" / "templates" / "pages" / "gallery.html"
EDUCATION_PY = ROOT / "app" / "education.py"
FAVICON_HX_32 = ROOT / "static" / "images" / "site" / "favicon-hx-32.png"
FAVICON_HX_64 = ROOT / "static" / "images" / "site" / "favicon-hx-64.png"
BRAND_MARK_104 = ROOT / "static" / "images" / "site" / "brand-mark-104.png"
BRAND_SOURCE_512 = ROOT / "assets" / "images" / "forever-hyx-512.png"
ZJU_LOGO_52 = ROOT / "static" / "images" / "site" / "zju-logo-52.png"
ZJU_LOGO_104 = ROOT / "static" / "images" / "site" / "zju-logo-104.png"
ZJU_LOGO_156 = ROOT / "static" / "images" / "site" / "zju-logo-156.png"
CUHK_LOGO_52 = ROOT / "static" / "images" / "site" / "cuhk-logo-52.png"
CUHK_LOGO_104 = ROOT / "static" / "images" / "site" / "cuhk-logo-104.png"
CUHK_LOGO_156 = ROOT / "static" / "images" / "site" / "cuhk-logo-156.png"
FONT_CSS = ROOT / "static" / "fonts" / "fonts.css"
SOURCE_SANS_FONT = ROOT / "static" / "fonts" / "source-sans-3-latin-v19.woff2"
SOURCE_SERIF_FONT = ROOT / "static" / "fonts" / "source-serif-4-latin-v14.woff2"
DANCING_FONT = ROOT / "static" / "fonts" / "dancing-script-latin-v29.woff2"
CHINESE_NAME_FONT = ROOT / "static" / "fonts" / "zhi-mang-xing-hyx-v19.woff2"


class HomepageEffectsPerformanceTests(TestCase):
    def test_news_links_match_standard_content_link_treatment(self) -> None:
        styles = STYLES_CSS.read_text()

        news_link = re.search(r"\.news-item a\s*\{(?P<body>.*?)\n\}", styles, re.S)
        news_hover = re.search(r"\.news-item a:hover\s*\{(?P<body>.*?)\n\}", styles, re.S)

        self.assertIsNotNone(news_link)
        self.assertIsNotNone(news_hover)
        self.assertIn("background: var(--link-gradient);", news_link.group("body"))
        self.assertIn("font-weight: 500;", news_link.group("body"))
        self.assertNotIn("border-bottom", news_link.group("body"))
        self.assertIn("text-decoration: underline;", news_hover.group("body"))
        self.assertNotIn("border-bottom", news_hover.group("body"))

    def test_lightfield_drift_is_composited_and_independent_of_input(self) -> None:
        source = LIGHTFIELD_JS.read_text()
        styles = STYLES_CSS.read_text()
        self.assertIn("requestIdleCallback", source)
        self.assertIn("animationDelay", source)
        self.assertIn("animationDuration", source)
        self.assertIn('document.addEventListener("visibilitychange"', source)
        self.assertIn("animation-play-state: paused", styles)
        self.assertIn("prefers-reduced-motion: reduce", styles)
        self.assertIn(".home-lightspot { animation: none !important; }", styles)
        self.assertIn("animation: light-drift", styles)
        drift = styles.split("@keyframes light-drift {", 1)[1].split("\n}", 1)[0]
        self.assertGreaterEqual(drift.count("transform:"), 4)
        for prop in ("filter:", "left:", "top:", "width:", "height:", "background:"):
            self.assertNotIn(prop, drift)
        for script in (source, LIQUID_GLASS_JS.read_text()):
            for event in (
                "pointermove",
                "mousemove",
                "touchmove",
                "requestAnimationFrame",
                "setInterval",
            ):
                self.assertNotIn(event, script)

    def test_effects_share_a_single_deferred_request(self) -> None:
        base = BASE_HTML.read_text()
        self.assertEqual(base.count("asset_url('js/effects/"), 1)
        self.assertIn("asset_url('js/effects/lightfield.min.js')", base)
        bundle = LIGHTFIELD_JS.with_suffix(".min.js").read_text()
        self.assertIn("home-lightspot", bundle)
        self.assertIn("feDisplacementMap", bundle)
        self.assertNotIn("pointermove", bundle)

    def test_page_entry_animates_only_visible_unfiltered_content_layers(self) -> None:
        styles = STYLES_CSS.read_text()
        source = SITE_HEADER_JS.read_text()

        self.assertNotIn("@keyframes pageLoad", styles)
        self.assertNotIn(".page-shell { animation:", styles)
        self.assertNotIn(".upload-grid { animation:", styles)
        self.assertIn("@keyframes pageContentEnter", styles)
        page_entry = re.search(r"^\.page-enter\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)
        self.assertIsNotNone(page_entry)
        self.assertIn("will-change: transform, opacity", page_entry.group("body"))
        self.assertIn("initPageEntry();", source)
        self.assertIn("rect.height <= maxAnimatedHeight", source)
        self.assertIn('body.classList.add("page-enter")', source)
        self.assertIn('body.classList.remove("page-enter")', source)
        self.assertNotIn("content-visibility: auto", styles)

        site_main = re.search(r"^\.site-main\s*\{(?P<body>.*?)\}", styles, re.S | re.M)
        footer = re.search(r"^footer\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)
        self.assertIsNotNone(site_main)
        self.assertIsNotNone(footer)
        self.assertNotIn("position:", site_main.group("body"))
        self.assertNotIn("z-index:", site_main.group("body"))
        self.assertNotIn("position:", footer.group("body"))
        self.assertNotIn("z-index:", footer.group("body"))
        self.assertEqual(len(re.findall(r"^footer\s*\{", styles, re.M)), 1)

        home_glass_hover = re.search(
            r"^\.home-glass:hover\s*\{(?P<body>.*?)\n\}",
            styles,
            re.S | re.M,
        )
        self.assertIsNotNone(home_glass_hover)
        self.assertIn("transform: translateY(-4px)", home_glass_hover.group("body"))

        for unused_selector in (
            ".home-glass-managed",
            ".home-glass-gutter",
            ".home-glass-core",
            ".home-glass-optics",
        ):
            self.assertNotIn(unused_selector, styles)

    def test_lightfield_and_card_shadows_stay_subtle(self) -> None:
        styles = STYLES_CSS.read_text()

        lightfield_block = re.search(r"\.home-lightfield\s*\{(?P<body>.*?)\n\}", styles, re.S)
        lightfield_before = re.search(
            r"\.home-lightfield::before\s*\{(?P<body>.*?)\n\}", styles, re.S
        )
        lightfield_after_blocks = re.findall(
            r"\.home-lightfield::after\s*\{(?P<body>.*?)\n\}", styles, re.S
        )
        spot_block = re.search(r"\.home-lightspot\s*\{(?P<body>.*?)\n\}", styles, re.S)
        card_block = re.search(r"^\.home-liquid-card\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)

        self.assertIsNotNone(lightfield_block)
        self.assertIsNotNone(lightfield_before)
        self.assertTrue(lightfield_after_blocks)
        self.assertIsNotNone(spot_block)
        self.assertIsNotNone(card_block)

        self.assertIn("contain: paint", lightfield_block.group("body"))
        self.assertNotIn("translateZ(0)", lightfield_block.group("body"))
        self.assertIn("filter: blur(108px)", lightfield_before.group("body"))
        self.assertIn("opacity: 0.82", lightfield_before.group("body"))
        lightfield_after = next(
            (body for body in lightfield_after_blocks if "background:" in body), ""
        )
        self.assertIn("opacity: 0.68", lightfield_after)
        self.assertNotIn("filter:", spot_block.group("body"))
        self.assertIn("opacity: var(--spot-opacity, 0.3)", spot_block.group("body"))
        self.assertIn("box-shadow: var(--functional-card-shadow)", card_block.group("body"))
        self.assertNotIn("0 24px 52px rgba(99, 112, 158, 0.135)", card_block.group("body"))

    def test_refraction_is_bounded_and_targets_only_the_functional_backdrop(self) -> None:
        source = LIQUID_GLASS_JS.read_text()
        styles = STYLES_CSS.read_text()
        self.assertIn("ResizeObserver", source)
        self.assertIn("width * height > 320000", source)
        self.assertIn("lenses.get(card)?.size === size", source)
        self.assertIn("prefers-reduced-transparency: reduce", source)
        self.assertIn("prefers-contrast: more", source)
        self.assertIn("forced-colors: active", source)
        self.assertNotIn('addEventListener("scroll"', source)
        self.assertNotIn("feGaussianBlur", source)
        self.assertEqual(source.count('"feDisplacementMap"'), 1)
        self.assertIn('in: "SourceGraphic"', source)
        self.assertIn('xChannelSelector: "R", yChannelSelector: "G"', source)
        self.assertIn("rgba.fill(0xff808080)", source)
        self.assertIn("Math.min(24, radius * .75)", source)
        self.assertIn("length <= radius - bevel", source)
        self.assertIn("Math.sqrt(128000 / (width * height))", source)
        self.assertIn("profile[Math.round(", source)
        self.assertNotIn("requestAnimationFrame", source)
        self.assertNotIn("pointermove", source)
        self.assertIn('"feImage", { x: 0, y: 0, width, height', source)
        self.assertIn(".home-liquid-card:not(.anchored-popover)", source)
        self.assertNotIn(".home-glass", source)
        for rule in re.findall(r"[^{}]*\{[^{}]*var\(--rim-lens,[^{}]*}", styles):
            self.assertNotIn(".home-glass", rule)
            self.assertNotIn("::", rule)
            for line in rule.splitlines():
                if "var(--rim-lens," in line:
                    self.assertIn("backdrop-filter: blur(", line)

    def test_glass_edges_do_not_create_nested_blurs(self) -> None:
        styles = STYLES_CSS.read_text()
        edges = re.findall(
            r"^[^{\n]*(?:\.home-glass::after|\.home-liquid-card::after|\.home-liquid-warp(?:::\w+)?|\.nav-island-warp)\s*\{([^}]+)}",
            styles,
            re.M,
        )
        self.assertTrue(edges)
        for edge in edges:
            self.assertNotIn("blur(", edge)
            self.assertNotIn("mask-composite: exclude", edge)
            self.assertNotIn("will-change:", edge)

    def test_glass_materials_retain_live_backdrop_blur(self) -> None:
        """Performance work must not flatten the site's translucent hierarchy."""
        styles = STYLES_CSS.read_text()

        glass_block = re.search(r"^\.home-glass\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)
        card_block = re.search(r"^\.home-liquid-card\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)
        mobile_card_block = re.search(
            r"\.home-liquid-card,\n\s*\.nav-mobile-panel\s*\{(?P<body>.*?)\n\s*\}",
            styles,
            re.S,
        )
        nav_block = re.search(
            r"^\.nav-island\.home-liquid-card\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M
        )

        self.assertIsNotNone(glass_block)
        self.assertIsNotNone(card_block)
        self.assertIsNotNone(mobile_card_block)
        self.assertIsNotNone(nav_block)

        glass_body = glass_block.group("body")
        self.assertIn("backdrop-filter: blur(var(--home-glass-blur))", glass_body)
        self.assertIn("-webkit-backdrop-filter: blur(var(--home-glass-blur))", glass_body)

        card_body = card_block.group("body")
        self.assertIn("backdrop-filter: blur(var(--functional-card-blur))", card_body)
        self.assertIn("-webkit-backdrop-filter: blur(var(--functional-card-blur))", card_body)
        self.assertNotIn("backdrop-filter: none", card_body)

        # Mobile breakpoint keeps a blur on the sidebar / mobile panel too.
        self.assertIn("backdrop-filter: blur(18px)", mobile_card_block.group("body"))
        self.assertIn("-webkit-backdrop-filter: blur(18px)", mobile_card_block.group("body"))

        nav_body = nav_block.group("body")
        self.assertIn("backdrop-filter: blur(8px)", nav_body)
        self.assertIn("-webkit-backdrop-filter: blur(8px)", nav_body)
        self.assertIn("saturate(155%)", nav_body)
        self.assertNotIn(".site-main .home-liquid-card", styles)
        self.assertNotIn(".site-main .home-glass", styles)

    def test_liquid_card_hover_lifts_like_document_card(self) -> None:
        """The functional sidebar card must hover-lift the same way as the
        document .home-glass card with a clean, tokenized shadow. The old
        transform:none freeze and page-specific hover variants stay gone."""
        styles = STYLES_CSS.read_text()

        hover_block = re.search(
            r"^\.home-liquid-card:hover\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M
        )
        self.assertIsNotNone(hover_block)
        hover_body = hover_block.group("body")

        self.assertIn("transform: translateY(-3px)", hover_body)
        self.assertNotIn("border-color:", hover_body)
        self.assertIn("box-shadow: var(--functional-card-hover-shadow)", hover_body)
        # No mouse-follow sheen var mutations on hover.
        self.assertNotIn("var(--liquid-sheen-opacity)", hover_body)
        self.assertNotIn("var(--liquid-rim-opacity)", hover_body)

    def test_nav_island_has_modest_drop_shadow_without_dirty_halo(self) -> None:
        """The top nav pill must carry a modest bottom drop shadow at rest so
        it doesn't float flat against the background, but no oversized far blur
        (no dirty halo). It does not lift on hover (transform: none)."""
        styles = STYLES_CSS.read_text()

        nav_block = re.search(
            r"^\.nav-island\.home-liquid-card\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M
        )
        nav_hover = re.search(
            r"^\.nav-island\.home-liquid-card:hover\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M
        )

        self.assertIsNotNone(nav_block)
        self.assertIsNotNone(nav_hover)
        nav_body = nav_block.group("body")
        nav_hover_body = nav_hover.group("body")

        # The shared rim owns the reflection. Nav shadows only ground the pill.
        self.assertIn("0 12px 32px rgba(55, 65, 95, 0.12)", nav_body)
        self.assertIn("0 3px 8px rgba(55, 65, 95, 0.055)", nav_body)
        for block in (nav_body, nav_hover_body):
            self.assertNotIn("inset ", block)
            self.assertNotIn("border-color:", block)
        self.assertNotIn("0 24px 50px", nav_body)
        self.assertNotIn("0 24px 50px", nav_hover_body)
        # The pill does not lift.
        self.assertNotIn("translateY", nav_hover_body)

    def test_glass_has_one_feathered_reflection_without_parallel_strokes(self) -> None:
        styles = STYLES_CSS.read_text()
        rim = re.search(
            r"^\.home-liquid-card::after,\s*\.home-glass::after\s*\{([^}]+)}", styles, re.M
        )
        self.assertIsNotNone(rim)
        reflection = rim.group(1)
        self.assertIn("border-radius: inherit", reflection)
        self.assertIn("inset: 0", reflection)
        self.assertIn("mask-image: var(--rim-light)", reflection)
        self.assertEqual(reflection.count("inset "), 1)
        for prop in ("padding:", "border:", "outline:", "backdrop-filter:", "animation:"):
            self.assertNotIn(prop, reflection)

        # The tint fades out from the same silhouette. No intermediate strokes
        # or inset elements should draw a second contour, even in dark mode.
        shade = re.search(r"^\.home-liquid-warp\s*\{([^}]+)}", styles, re.M)
        self.assertIsNotNone(shade)
        self.assertIn("inset: 0", shade.group(1))
        self.assertEqual(shade.group(1).count("inset "), 1)
        self.assertRegex(shade.group(1), r"box-shadow: inset 0 0 \d+px rgba\(")
        self.assertNotIn(".home-liquid-warp::", styles)
        for shadow in re.findall(r"--functional-card-(?:hover-)?shadow:\s*([^;]+);", styles):
            self.assertNotIn("inset ", shadow)
        for block in re.findall(
            r"^(?:\[data-theme=\"dark\"\] )?\.(?:home-liquid-card|home-glass)(?::hover)?\s*\{([^}]+)}",
            styles,
            re.M,
        ):
            self.assertNotRegex(block, r"border:\s*[1-9]|inset [\d-]")
        for token in (
            "--liquid-light-x",
            "--liquid-light-y",
            "--liquid-glow",
            "--liquid-angle",
            "--liquid-sheen-opacity",
            "--liquid-rim-opacity",
        ):
            self.assertNotIn(f"var({token})", styles)

    def test_site_exposes_three_stable_card_roles_and_unified_pills(self) -> None:
        """Navigation, functional cards, and document cards are the only card
        materials; page names must not introduce a fourth variant."""
        styles = STYLES_CSS.read_text()
        base = BASE_HTML.read_text()

        root_block = re.search(r"^:root\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)
        self.assertIsNotNone(root_block)
        root_body = root_block.group("body")
        for token in (
            "--functional-card-background",
            "--functional-card-border",
            "--functional-card-shadow",
            "--document-card-face-top",
            "--document-card-face-bottom",
            "--document-card-blur",
            "--pill-rest-background",
            "--pill-lit-background",
            "--pill-lit-shadow",
            "--pill-primary-soft-background",
            "--pill-primary-soft-border",
            "--pill-primary-soft-shadow",
            "--pill-warning-background",
            "--pill-warning-border",
            "--pill-warning-shadow",
            "--button-radius",
            "--control-radius",
            "--button-neutral-background",
            "--button-primary-background",
            "--button-primary-soft-background",
            "--button-warning-background",
            "--button-danger-background",
        ):
            self.assertIn(token, root_body, f":root must declare {token}")

        card_block = re.search(r"^\.home-liquid-card\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)
        glass_block = re.search(r"^\.home-glass\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)
        chip_block = re.search(r"^\.chip\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)
        self.assertIsNotNone(card_block)
        self.assertIsNotNone(glass_block)
        self.assertIsNotNone(chip_block)

        card_body = card_block.group("body")
        self.assertIn("background: var(--functional-card-background)", card_body)
        self.assertIn("box-shadow: var(--functional-card-shadow)", card_body)
        self.assertIn("blur(var(--functional-card-blur))", card_body)

        glass_body = glass_block.group("body")
        self.assertIn("var(--document-card-face-top)", glass_body)
        self.assertIn("var(--document-card-shadow)", glass_body)
        self.assertIn("var(--document-card-blur)", glass_body)

        chip_body = chip_block.group("body")
        self.assertIn("var(--button-neutral-background)", chip_body)
        self.assertIn("var(--button-neutral-shadow)", chip_body)
        self.assertIn("border-radius: var(--button-radius)", chip_body)
        self.assertIn("backdrop-filter: none", chip_body)
        self.assertNotIn("backdrop-filter: blur", chip_body)

        self.assertNotIn(".home-liquid-card.layered-filter-card", styles)
        self.assertNotIn(".publication-page-card.home-glass", styles)
        self.assertIsNone(re.search(r"^\.home-content\s*\{", styles, re.M))

        home = HOME_HTML.read_text()
        upload = (ROOT / "app/templates/pages/upload.html").read_text()
        anniversary = (ROOT / "static/js/components/anniversary-calendar.js").read_text()
        self.assertIn("card home-liquid-card home-profile-card", home)
        self.assertIn("card home-liquid-card home-news-card", home)
        self.assertIn("card home-liquid-card upload-sidebar", upload)
        self.assertIn("card home-liquid-card anniversary-card", anniversary)
        self.assertIn("card home-glass upload-panel", upload)

        self.assertIn("asset_url('css/styles.min.css')", base)

    def test_nav_island_uses_dedicated_optical_material(self) -> None:
        styles = STYLES_CSS.read_text()
        nav = re.search(r"^\.nav-island\.home-liquid-card\s*\{([^}]+)}", styles, re.M)
        self.assertIsNotNone(nav)
        self.assertIn("var(--rim-lens,)", nav.group(1))
        self.assertIn("border-radius: 999px", nav.group(1))
        self.assertIn(".nav-island.home-liquid-card:hover", styles)
        self.assertNotIn(".nav-island:hover {\n    transform:", styles)

    def test_calendar_includes_linked_2026_and_2027_conference_deadlines(self) -> None:
        calendar = (ROOT / "static/js/components/anniversary-calendar.js").read_text()
        data = (ROOT / "static/js/components/anniversary-data.js").read_text()
        styles = STYLES_CSS.read_text()

        self.assertIn('<h3 class="anniversary-card-title">Calendar</h3>', calendar)
        self.assertIn("Conference DDL", calendar)
        self.assertIn('document.createElement(isDeadline ? "a" : "span")', calendar)
        self.assertIn('cell.target = "_blank"', calendar)
        self.assertIn('cell.rel = "noopener noreferrer"', calendar)
        self.assertIn("is-deadline", calendar)
        self.assertIn("getPendingConferenceDeadlines", calendar)
        self.assertIn("2027 DDL · TBA", calendar)

        expected_deadlines = (
            (2025, 2, 12, "ASPLOS 2026"),
            (2025, 7, 1, "HPCA 2026"),
            (2025, 7, 20, "ASPLOS 2026"),
            (2025, 10, 17, "ISCA 2026"),
            (2025, 10, 19, "DAC 2026"),
            (2026, 3, 7, "MICRO 2026"),
            (2026, 3, 14, "ICCAD 2026"),
            (2026, 3, 15, "ASPLOS 2027"),
            (2026, 6, 31, "HPCA 2027"),
            (2026, 8, 9, "ASPLOS 2027"),
        )
        for year, month, day, title in expected_deadlines:
            pattern = (
                rf"year:\s*{year},\s*month:\s*{month},\s*day:\s*{day},"
                rf'\s*title:\s*"{re.escape(title)}"'
            )
            self.assertRegex(data, pattern)

        for conference in ("ISCA", "MICRO", "HPCA", "ASPLOS", "DAC", "ICCAD"):
            self.assertIn(conference, data)
        for official_url in (
            "https://iscaconf.org/isca2026/submit/callforpapers.php",
            "https://microarch.org/micro59/submit/papers.php",
            "https://2026.hpca-conf.org/track/hpca-2026-main-conference#Call-for-Papers",
            "https://www.asplos-conference.org/asplos2027/cfp/",
            "https://dac.com/2026/research-manuscript-submissions",
            "https://iccad.com/2026/events/paper-submission-deadline",
        ):
            self.assertIn(official_url, data)

        deadline_block = re.search(
            r"^\.anniversary-day\.is-deadline\s*\{(?P<body>.*?)\n\}",
            styles,
            re.S | re.M,
        )
        self.assertIsNotNone(deadline_block)
        self.assertIn(
            "linear-gradient(135deg, var(--warning), var(--danger))",
            deadline_block.group("body"),
        )
        self.assertIn("box-shadow: var(--button-warning-shadow)", deadline_block.group("body"))

    def test_profile_name_uses_handwritten_font_stack(self) -> None:
        styles = STYLES_CSS.read_text()
        base = BASE_HTML.read_text()

        self.assertIn("dancing-script-latin-v29.woff2", HOME_HTML.read_text())
        self.assertNotIn("Allura", base)
        self.assertIn("asset_url('css/styles.min.css')", base)
        self.assertIn("zhi-mang-xing-hyx-v19.woff2", HOME_HTML.read_text())
        self.assertIn("--font-hand-en", styles)
        self.assertIn("--font-hand-cn", styles)

        en_block = re.search(r"\.profile-name\s*\{(?P<body>.*?)\n\}", styles, re.S)
        cn_block = re.search(r"\.profile-name-cn\s*\{(?P<body>.*?)\n\}", styles, re.S)
        self.assertIsNotNone(en_block)
        self.assertIsNotNone(cn_block)
        en_body = en_block.group("body")
        self.assertIn("var(--font-hand-en)", en_body)
        self.assertIn("display: block", en_body)
        self.assertIn("width: fit-content", en_body)
        self.assertIn("margin: 0 auto", en_body)
        self.assertIn("var(--font-hand-cn)", cn_block.group("body"))
        self.assertIn("Dancing Script", styles)
        self.assertNotIn("Allura", styles)
        self.assertIn("Zhi Mang Xing", styles)
        self.assertIn("STXingkai", styles)

    def test_homepage_headings_share_the_news_popover_typeface(self) -> None:
        styles = STYLES_CSS.read_text()

        for selector in (".news-title", ".news-popover-title", ".section-title"):
            block = re.search(
                r"(?m)^" + re.escape(selector) + r"\s*\{(?P<body>.*?)\n\}",
                styles,
                re.S,
            )
            self.assertIsNotNone(block)
            self.assertIn("font-family: var(--font-display);", block.group("body"))

        news_title = re.search(r"\.news-title\s*\{(?P<body>.*?)\n\}", styles, re.S)
        self.assertIsNotNone(news_title)
        self.assertIn("font-weight: 600;", news_title.group("body"))
        self.assertIn("letter-spacing: -0.01em;", news_title.group("body"))

    def test_section_headings_align_with_the_prose_without_an_accent_bar(self) -> None:
        styles = STYLES_CSS.read_text()
        rules = re.findall(r"^[^{}\n]*\.section-title\s*\{([^}]+)}", styles, re.M)
        self.assertTrue(rules)
        for body in rules:
            self.assertNotRegex(body, r"border-(?:left|inline-start)|padding-(?:left|inline-start)")
            self.assertNotIn("background", body)
        self.assertIn("text-wrap: balance", "".join(rules))

    def test_self_hosted_fonts_are_preloaded_without_third_party_requests(self) -> None:
        base = BASE_HTML.read_text()
        home = HOME_HTML.read_text()
        font_css = FONT_CSS.read_text()

        self.assertIn('rel="preload"', base)
        self.assertEqual(base.count('as="font" type="font/woff2" crossorigin'), 2)
        self.assertEqual(home.count('as="font" type="font/woff2" crossorigin'), 2)
        self.assertIn("asset_url('fonts/fonts.css')", base)
        self.assertIn("Source Sans 3", font_css)
        self.assertIn("Source Serif 4", font_css)
        self.assertIn("Dancing Script", font_css)
        self.assertIn("Zhi Mang Xing", font_css)
        self.assertNotIn("fonts.googleapis.com", base + home + font_css)
        self.assertNotIn("fonts.gstatic.com", base + home + font_css)
        for font_path in (
            SOURCE_SANS_FONT,
            SOURCE_SERIF_FONT,
            DANCING_FONT,
            CHINESE_NAME_FONT,
        ):
            self.assertTrue(font_path.exists())
            self.assertGreater(font_path.stat().st_size, 1000)

    def test_brand_mark_and_favicon_use_right_sized_static_assets(self) -> None:
        base = BASE_HTML.read_text()
        styles = STYLES_CSS.read_text()

        self.assertIn("asset_url('images/site/favicon-hx-32.png')", base)
        self.assertIn("asset_url('images/site/favicon-hx-64.png')", base)
        self.assertNotIn("asset_url('images/site/favicon-32.png')", base)
        self.assertNotIn("asset_url('images/site/favicon-64.png')", base)
        self.assertIn("asset_url('images/site/brand-mark-104.png')", base)
        self.assertIn('class="nav-brand-icon"', base)
        self.assertNotIn('<svg class="nav-brand-icon"', base)
        self.assertNotIn("nav-brand-label", base)
        self.assertEqual(base.count('data-route="/">Homepage</a>'), 2)
        self.assertNotIn('data-route="/">Home</a>', base)
        self.assertNotIn("/uploads/favicon.png", base)
        nav_icon = re.search(r"\.nav-brand-icon\s*\{(?P<body>.*?)\n\}", styles, re.S)
        self.assertIsNotNone(nav_icon)
        self.assertIn("width: 52px;", nav_icon.group("body"))
        self.assertIn("height: auto;", nav_icon.group("body"))
        nav_brand = re.search(r"\.nav-brand\s*\{(?P<body>.*?)\n\}", styles, re.S)
        self.assertIsNotNone(nav_brand)
        self.assertIn("margin-left: 4px;", nav_brand.group("body"))

        for path, expected_size in (
            (FAVICON_HX_32, (32, 32)),
            (FAVICON_HX_64, (64, 64)),
            (BRAND_MARK_104, (104, 48)),
            (BRAND_SOURCE_512, (512, 512)),
        ):
            data = path.read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", data[16:24]), expected_size)

        with Image.open(FAVICON_HX_64).convert("RGBA") as favicon:
            alpha_bbox = favicon.getchannel("A").getbbox()
            self.assertIsNotNone(alpha_bbox)
            self.assertGreaterEqual(alpha_bbox[2] - alpha_bbox[0], 58)
            self.assertGreaterEqual(alpha_bbox[3] - alpha_bbox[1], 38)
            self.assertLessEqual(alpha_bbox[3] - alpha_bbox[1], 46)

    def test_brand_mark_and_favicon_follow_the_active_accent_palette(self) -> None:
        source = BRAND_THEME_JS.read_text()
        index = SITE_HEADER_INDEX_JS.read_text()
        build = (ROOT / "scripts" / "build_frontend.py").read_text()

        self.assertIn('document.addEventListener("homepage:accentchange", scheduleRender)', source)
        self.assertIn('brandThemeColor(styles, "--accent-500"', source)
        self.assertIn('brandThemeColor(styles, "--accent-cyan-400"', source)
        self.assertIn('brandThemeColor(styles, "--accent-vivid-400"', source)
        self.assertIn('context.globalCompositeOperation = "source-in"', source)
        self.assertIn('canvas.toDataURL("image/png")', source)
        self.assertIn('document.querySelectorAll(\'link[rel="icon"][type="image/png"]\')', source)
        self.assertIn('import { initBrandTheme } from "./brand-theme.js";', index)
        self.assertLess(index.index("initBrandTheme();"), index.index("initAccentTheme();"))
        self.assertIn('"brand-theme.js",', build)

    def test_page_images_reserve_layout_and_decode_asynchronously(self) -> None:
        home = HOME_HTML.read_text()
        gallery = GALLERY_HTML.read_text()
        education = EDUCATION_PY.read_text()

        self.assertIn('width="240" height="240" decoding="async"', home)
        self.assertEqual(gallery.count('loading="lazy" decoding="async"'), 2)
        self.assertIn('width="52" height="52" decoding="async"', education)

    def test_education_logo_uses_density_matched_static_assets(self) -> None:
        html = parse_education_timeline(
            "- **Zhejiang University** | 2023 - Present\n"
            "  *Bachelor of Engineering*\n"
            "  ![ZJU](/uploads/zju.png)"
        )

        self.assertIn(asset_url("images/site/zju-logo-52.png"), html)
        self.assertIn(f"{asset_url('images/site/zju-logo-104.png')} 2x", html)
        self.assertIn(f"{asset_url('images/site/zju-logo-156.png')} 3x", html)
        self.assertNotIn('src="/uploads/zju.png"', html)
        self.assertLess(html.index(" srcset="), html.index(" src="))

        for path, expected_size in (
            (ZJU_LOGO_52, 52),
            (ZJU_LOGO_104, 104),
            (ZJU_LOGO_156, 156),
        ):
            data = path.read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", data[16:24]), (expected_size, expected_size))

    def test_cuhk_education_logo_uses_compact_density_matched_assets(self) -> None:
        html = parse_education_timeline(
            "- **Chinese University of Hong Kong** | 2027 - 2031(expected)\n"
            "  *Doctor of Philosophy, Computer Science and Engineering*\n"
            "  ![CUHK](/uploads/cuhk.png)"
        )

        self.assertIn(asset_url("images/site/cuhk-logo-52.png"), html)
        self.assertIn(f"{asset_url('images/site/cuhk-logo-104.png')} 2x", html)
        self.assertIn(f"{asset_url('images/site/cuhk-logo-156.png')} 3x", html)
        self.assertNotIn('src="/uploads/cuhk.png"', html)

        for path, expected_size in (
            (CUHK_LOGO_52, 52),
            (CUHK_LOGO_104, 104),
            (CUHK_LOGO_156, 156),
        ):
            data = path.read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", data[16:24]), (expected_size, expected_size))

    def test_education_degree_and_program_render_on_separate_lines(self) -> None:
        html = parse_education_timeline(
            "- **Zhejiang University** | 2023 - 2027(expected)\n"
            "  *Bachelor of Engineering, Information Security*"
        )

        self.assertIn('<span class="edu-degree">Bachelor of Engineering</span>', html)
        self.assertIn('<span class="edu-program">Information Security</span>', html)

    def test_education_role_does_not_split_commas_inside_markdown_links(self) -> None:
        html = parse_education_timeline(
            "- **Example University** | 2027 - 2031(expected)\n"
            "  *[Doctor of Philosophy, Honours](https://example.com/program,a), Computer Science*"
        )

        self.assertIn(
            '<span class="edu-degree"><a href="https://example.com/program,a" '
            'class="link-styled">Doctor of Philosophy, Honours</a></span>',
            html,
        )
        self.assertIn('<span class="edu-program">Computer Science</span>', html)

    def test_education_date_aligns_with_section_content_on_desktop(self) -> None:
        styles = STYLES_CSS.read_text()
        item_rule = re.search(r"\.edu-timeline-item\s*\{(?P<body>.*?)\n\}", styles, re.S)
        date_rule = re.search(r"\.edu-timeline-date\s*\{(?P<body>.*?)\n\}", styles, re.S)
        connector_rule = re.search(
            r"\.edu-timeline-item::after\s*\{(?P<body>.*?)\n\}", styles, re.S
        )

        self.assertIsNotNone(item_rule)
        self.assertIsNotNone(date_rule)
        self.assertIsNotNone(connector_rule)
        self.assertIn("grid-template-columns: 154px 36px 1fr;", item_rule.group("body"))
        self.assertIn("text-align: left;", date_rule.group("body"))
        self.assertIn("white-space: nowrap;", date_rule.group("body"))
        self.assertNotIn("text-align: right;", date_rule.group("body"))
        self.assertIn("left: calc(154px + 17px);", connector_rule.group("body"))

    def test_education_logo_overrides_generic_prose_image_style(self) -> None:
        styles = STYLES_CSS.read_text()
        base = BASE_HTML.read_text()

        prose_img = re.search(r"\.prose img\s*\{(?P<body>.*?)\n\}", styles, re.S)
        edu_logo = re.search(r"\.prose \.edu-logo\s*\{(?P<body>.*?)\n\}", styles, re.S)

        self.assertIsNotNone(prose_img)
        self.assertIsNotNone(edu_logo)
        self.assertLess(prose_img.start(), edu_logo.start())

        edu_logo_body = edu_logo.group("body")
        self.assertIn("height: 52px", edu_logo_body)
        self.assertIn("width: auto", edu_logo_body)
        self.assertIn("max-width: none", edu_logo_body)
        self.assertIn("margin: 0", edu_logo_body)
        self.assertIn("border-radius: 0", edu_logo_body)
        self.assertIn("asset_url('css/styles.min.css')", base)

    def test_inline_code_avoids_backdrop_filter_line_artifacts(self) -> None:
        styles = STYLES_CSS.read_text()

        inline_code = re.search(r"\.prose code\s*\{(?P<body>[^}]*)\}", styles, re.S)

        self.assertIsNotNone(inline_code)
        inline_code_body = inline_code.group("body")
        self.assertNotIn("backdrop-filter", inline_code_body)
        self.assertIn("box-decoration-break: clone", inline_code_body)
        self.assertIn("-webkit-box-decoration-break: clone", inline_code_body)

    def test_daily_cards_avoid_nested_backdrop_repaint_cost(self) -> None:
        styles = STYLES_CSS.read_text()

        daily_action = re.search(r"\.daily-action-button\s*\{(?P<body>.*?)\n\}", styles, re.S)

        self.assertIsNotNone(daily_action)
        self.assertNotIn(".daily-card.home-glass", styles)
        self.assertIn("backdrop-filter: none", daily_action.group("body"))
        self.assertIn("-webkit-backdrop-filter: none", daily_action.group("body"))
        self.assertNotIn("backdrop-filter: blur", daily_action.group("body"))

    def test_news_expansion_uses_anchored_functional_popover(self) -> None:
        source = SITE_HEADER_JS.read_text()
        styles = STYLES_CSS.read_text()

        self.assertIn('fetch("/api/site/news"', source)
        self.assertNotIn('fetch("/api/site/home"', source)
        self.assertIn(
            "asset_url('js/components/site-header.min.js')",
            BASE_HTML.read_text(),
        )
        self.assertIn('"anchored-popover card home-liquid-card news-popover"', source)
        self.assertIn('wrap.className = "home-news-popover-content"', source)
        self.assertIn('placement: "right-start"', source)
        self.assertIn("window.HomepageAnchoredPopover", source)
        self.assertIn("window.visualViewport", source)
        self.assertIn("getBoundingClientRect()", source)
        self.assertIn('".anchored-popover.is-positioned"', source)
        self.assertNotIn("news-modal-overlay", source)
        self.assertNotIn('document.body.style.overflow = "hidden"', source)

        self.assertIn(".anchored-popover.home-liquid-card", styles)
        self.assertIn(".news-popover", styles)
        self.assertIn(".home-news-popover-content", styles)
        self.assertNotIn(".news-modal-overlay", styles)
        popover = re.search(r"\.news-popover\s*\{(?P<body>.*?)\n\}", styles, re.S)
        self.assertIsNotNone(popover)
        self.assertIn("width: min(460px, calc(100vw - 24px))", popover.group("body"))
        self.assertNotIn("background:", popover.group("body"))
        self.assertNotIn("backdrop-filter", popover.group("body"))

    def test_navigation_palette_supports_synced_and_independent_themes(self) -> None:
        source = SITE_HEADER_JS.read_text()
        template = BASE_HTML.read_text()
        styles = STYLES_CSS.read_text()

        theme_position = template.index('id="themeToggle"')
        palette_position = template.index('id="accentThemeToggle"')
        account_position = template.index('class="action-btn nav-account-link"')
        self.assertLess(theme_position, palette_position)
        self.assertLess(palette_position, account_position)

        self.assertIn('id="accentPalettePopover"', template)
        self.assertIn('aria-labelledby="accentPaletteTitle"', template)
        self.assertIn('id="accentSyncToggle"', template)
        self.assertIn('role="switch"', template)
        self.assertIn('aria-checked="true"', template)
        self.assertIn('id="accentModeSelector"', template)
        self.assertIn('data-accent-mode="light"', template)
        self.assertIn('data-accent-mode="dark"', template)
        self.assertEqual(template.count("data-accent-preset="), 6)
        self.assertIn('id="accentColorField"', template)
        self.assertIn('id="accentHueSlider"', template)
        self.assertIn('id="accentHexInput"', template)
        self.assertLess(
            template.index("homepage_accent_theme_v1"),
            template.index("asset_url('css/styles.min.css')"),
        )

        self.assertIn('var ACCENT_STORAGE_KEY = "homepage_accent_theme_v1"', source)
        self.assertIn("state.sync = !state.sync", source)
        self.assertIn("state.dark = accentDeriveDarkDescriptor(state.light)", source)
        self.assertIn("localStorage.setItem(ACCENT_STORAGE_KEY, JSON.stringify(state))", source)
        self.assertIn("function accentEnsureContrast", source)
        self.assertIn('variables["--accent-ink"]', source)
        self.assertIn("normalizedStateChanged", source)
        self.assertIn('new CustomEvent("homepage:accentchange"', source)
        self.assertIn('new CustomEvent("homepage:popoverclose"', source)
        self.assertIn("setPointerCapture(event.pointerId)", source)
        self.assertIn("originalTheme = accentCurrentTheme()", source)
        self.assertIn('root.setAttribute("data-theme", originalTheme)', source)

        self.assertIn(".accent-palette-popover", styles)
        self.assertIn(".accent-sync-switch.is-on", styles)
        self.assertIn(".accent-mode-selector[hidden]", styles)
        self.assertIn("grid-template-columns: repeat(6, minmax(0, 1fr))", styles)
        self.assertIn(".accent-color-field", styles)
        self.assertIn("linear-gradient(to top, #000, transparent)", styles)
        self.assertIn(".accent-hue-slider", styles)
        self.assertIn("--accent-foreground: #fff", styles)
        self.assertIn("--theme-pill-rest-background:", styles)
        self.assertIn("--accent-ink: var(--accent-500)", styles)

    def test_profile_location_uses_lazy_accessible_yuquan_map_popover(self) -> None:
        source = LOCATION_MAP_JS.read_text()
        template = HOME_HTML.read_text()
        styles = STYLES_CSS.read_text()

        self.assertIn("Zhejiang University, Yuquan Campus", template)
        self.assertIn("38 Zheda Road, Hangzhou 310027, China", template)
        self.assertIn('<span class="location-copy">', template)
        self.assertIn("<span>Zhejiang University</span>", template)
        self.assertIn("<span>Yuquan Campus</span>", template)
        self.assertIn(
            '<span class="location-affiliation">College of Computer Science and Technology</span>',
            template,
        )
        self.assertNotIn(
            "<span>Zhejiang University, Yuquan Campus,<br>Hangzhou, 310027, China</span>",
            template,
        )
        self.assertIn('class="campus-gate-link"', template)
        self.assertIn('href="http://www.cs.zju.edu.cn/"', template)
        self.assertIn('class="yuquan-gate-silhouette"', template)
        self.assertIn('preserveAspectRatio="none"', template)
        self.assertIn('id="yuquanGateGradient"', template)
        self.assertIn('class="yuquan-gate-gradient-start"', template)
        self.assertIn('class="yuquan-gate-gradient-end"', template)
        self.assertIn('fill="url(#yuquanGateGradient)" mask="url(#yuquanGateMask)"', template)
        self.assertIn('id="locationMapTrigger"', template)
        self.assertIn('aria-haspopup="dialog"', template)
        self.assertIn('id="locationMapPopover"', template)
        self.assertIn('role="dialog"', template)
        self.assertIn('loading="lazy"', template)
        self.assertIn("openstreetmap.org/export/embed.html", template)
        self.assertIn("openstreetmap.org/way/28907128", template)
        self.assertIn("asset_url('js/components/location-map.min.js')", template)

        self.assertIn("window.HomepageAnchoredPopover", source)
        self.assertIn('trigger.addEventListener("pointerenter", openFromPointer)', source)
        self.assertIn('event.pointerType === "touch"', source)
        self.assertIn('placement: "right-start"', source)
        self.assertIn('frame.setAttribute("src", source)', source)
        self.assertIn('frame.removeAttribute("data-src")', source)
        self.assertIn("controller.close(popover, restoreFocus)", source)

        self.assertIn(".location-map-popover", styles)
        self.assertIn("width: min(420px, calc(100vw - 24px))", styles)
        self.assertIn(".location-map-frame-shell", styles)
        self.assertIn(".profile-location", styles)
        self.assertIn(".campus-gate-link", styles)
        self.assertIn(".yuquan-gate-gradient-start", styles)
        self.assertIn("stop-color: var(--accent-400)", styles)
        self.assertIn("stop-color: var(--accent-600)", styles)
        self.assertIn("@media (prefers-reduced-motion: reduce)", styles)

    def test_upload_editors_share_anchored_popover_and_segmented_visibility(self) -> None:
        source = UPLOAD_MANAGER_JS.read_text()
        template = UPLOAD_HTML.read_text()
        styles = STYLES_CSS.read_text()

        self.assertIn("popoverController.open(metaPopover, anchor", source)
        self.assertIn("popoverController.open(renamePopover, anchor", source)
        self.assertIn('placement: "bottom-end"', source)
        self.assertNotIn('classList.add("active")', source)
        self.assertIn(
            'class="anchored-popover card home-liquid-card upload-edit-popover',
            template,
        )
        self.assertNotIn("lightbox-overlay upload-meta-modal", template)
        self.assertIn('class="upload-meta-grid"', template)
        self.assertEqual(template.count('name="metaGalleryVisibilityOption"'), 3)
        self.assertIn('value="hidden"', template)
        self.assertIn('value="public"', template)
        self.assertIn('value="private"', template)
        self.assertNotIn('<select id="metaGalleryVisibility"', template)
        self.assertIn(".upload-visibility-input:checked + .upload-visibility-option", styles)

    def test_site_actions_share_semantic_button_material_and_radius(self) -> None:
        styles = STYLES_CSS.read_text()
        upload = UPLOAD_HTML.read_text()

        button = re.search(r"^\.btn\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)
        primary = re.search(r"^\.btn-primary\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)
        like = re.search(
            r"^\.daily-action-button\.daily-action-like\s*\{(?P<body>.*?)\n\}",
            styles,
            re.S | re.M,
        )
        field = re.search(r"^\.form-input\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)

        self.assertIsNotNone(button)
        self.assertIsNotNone(primary)
        self.assertIsNotNone(like)
        self.assertIsNotNone(field)
        self.assertIn("border-radius: var(--button-radius)", button.group("body"))
        self.assertIn("background: var(--button-neutral-background)", button.group("body"))
        self.assertIn("box-shadow: var(--button-neutral-shadow)", button.group("body"))
        self.assertIn("background: var(--button-primary-background)", primary.group("body"))
        self.assertIn("border-color: var(--button-primary-border)", primary.group("body"))
        self.assertIn("box-shadow: var(--button-primary-shadow)", primary.group("body"))
        self.assertIn("background: var(--button-primary-soft-background)", like.group("body"))
        self.assertIn("border-color: var(--button-primary-soft-border)", like.group("body"))
        self.assertIn("box-shadow: var(--button-primary-soft-shadow)", like.group("body"))
        self.assertNotIn("background: var(--button-primary-background)", like.group("body"))
        self.assertIn(".daily-action-button.daily-action-like:hover,", styles)
        self.assertIn(".daily-action-button.daily-action-like:active:not(:disabled),", styles)
        self.assertIn(".daily-action-button.daily-action-like:disabled,", styles)
        self.assertIn("border-radius: var(--control-radius)", field.group("body"))
        self.assertNotIn("background: var(--primary)", primary.group("body"))

        self.assertIn('class="btn btn-primary upload-folder-add"', upload)
        self.assertIn('aria-label="Create folder"', upload)
        self.assertIn('class="btn btn-primary btn-block upload-start"', upload)
        self.assertIn('class="btn upload-quiet-action" data-nav-home', upload)
        self.assertIn('class="btn upload-quiet-action" id="refreshBtn"', upload)

    def test_navigation_details_cover_keyboard_touch_and_mobile_search(self) -> None:
        source = SITE_HEADER_JS.read_text()
        styles = STYLES_CSS.read_text()

        self.assertIn('link.setAttribute("aria-current", "page")', source)
        self.assertIn('if (!intendedPath || intendedPath === "/upload")', source)
        self.assertIn("searchTrigger.inert = hidden", source)
        self.assertIn("navMobilePanel.inert = true", source)
        self.assertIn('window.matchMedia("(max-width: 820px)")', source)
        self.assertIn("(useIsland ? navIsland : input).getBoundingClientRect()", source)
        self.assertIn("window.visualViewport", source)
        self.assertIn("touch-action: manipulation", styles)
        self.assertIn("transform: scale(0.97)", styles)
        self.assertIn(".search-bar-container:focus-within", styles)
        self.assertIn('root.classList.add("nav-booting")', source)
        self.assertIn('root.classList.remove("nav-booting")', source)
        self.assertIn(".nav-booting .nav-links a", styles)

        nav_link = re.search(r"^\.nav-links a\s*\{(?P<body>.*?)\n\}", styles, re.S | re.M)
        self.assertIsNotNone(nav_link)
        transition = re.search(r"transition:(?P<body>.*?);", nav_link.group("body"), re.S)
        self.assertIsNotNone(transition)
        self.assertIn("transform", transition.group("body"))
        self.assertIn("opacity", transition.group("body"))
        for repaint_property in ("background", "border-color", "box-shadow", "color"):
            self.assertNotIn(repaint_property, transition.group("body"))

    def test_homepage_honors_apple_accessibility_preferences(self) -> None:
        source = SITE_HEADER_JS.read_text()
        liquid_source = LIQUID_GLASS_JS.read_text()
        styles = STYLES_CSS.read_text()

        self.assertIn('popover.setAttribute("role", "dialog")', source)
        self.assertIn('button.setAttribute("aria-haspopup", "dialog")', source)
        self.assertIn("popover.inert = true", source)
        self.assertNotIn('setAttribute("aria-modal", "true")', source)
        self.assertIn("prefers-reduced-transparency: reduce", styles)
        self.assertIn("prefers-contrast: more", styles)
        self.assertIn("forced-colors: active", styles)
        self.assertIn(
            "@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px)))",
            styles,
        )
        self.assertIn(".nav-mobile-panel .home-liquid-warp", styles)
        self.assertIn("(hover: hover) and (pointer: fine)", liquid_source)

    def test_floating_navigation_keeps_sticky_positioning(self) -> None:
        styles = STYLES_CSS.read_text()

        self.assertIn("@supports (overflow: clip)", styles)
        self.assertIn("html, body { overflow-x: clip; }", styles)
