/* ---------------------------------------------------------------------------
 * Paper reader
 *
 * Places the daily runner's annotations on the sentences they quote. The
 * runner stored, for every note, the paragraph and the character range of a
 * verbatim quote. Paragraph text is rebuilt here with the same rule the runner
 * used, and a note only lands on the page when the text under its range is
 * exactly the quoted text.
 * ------------------------------------------------------------------------- */
(function () {
  "use strict";

  var HTML_NS = "http://www.w3.org/1999/xhtml";
  var MATH_PLACEHOLDER = "\ufffc";
  // The same whitespace set the runner collapses; written out so both sides agree.
  var WS_CHARS = " \\t\\n\\r\\f\\v\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000";
  var WS_CHAR = new RegExp("[" + WS_CHARS + "]");
  var BLOCK_TAGS = { p: true, figcaption: true };
  var SKIPPED_TAGS = { script: true, style: true, noscript: true, template: true, annotation: true, "annotation-xml": true };
  var SKIPPED_CLASSES = ["ltx_note", "ltx_pubnotes"];
  var EXCLUDED_TAGS = { nav: true, footer: true };
  var EXCLUDED_CLASSES = [
    "ltx_bibliography", "ltx_TOC", "ltx_listing_data",
    "ltx_page_footer", "ltx_page_logo", "ltx_page_navbar", "ltx_page_usage",
  ];
  var OPEN_DELAY = 140;
  var CLOSE_DELAY = 320;

  function hasAnyClass(element, names) {
    for (var index = 0; index < names.length; index++) {
      if (element.classList.contains(names[index])) return true;
    }
    return false;
  }

  function isSkipped(element) {
    return Boolean(SKIPPED_TAGS[element.localName] || element.hidden || hasAnyClass(element, SKIPPED_CLASSES));
  }

  function isExcluded(element) {
    return Boolean(EXCLUDED_TAGS[element.localName] || hasAnyClass(element, EXCLUDED_CLASSES));
  }

  function isBlock(element) {
    return element.namespaceURI === HTML_NS && Boolean(BLOCK_TAGS[element.localName] || element.classList.contains("ltx_p"));
  }

  /* A block is any paragraph or caption that is not inside another one and
     not inside a subtree the reader leaves out. */
  function collectBlocks(root) {
    var blocks = [];
    (function walk(node) {
      var children = node.children;
      for (var index = 0; index < children.length; index++) {
        var element = children[index];
        if (isExcluded(element) || isSkipped(element)) continue;
        if (isBlock(element)) {
          blocks.push(element);
          continue;
        }
        walk(element);
      }
    })(root);
    return blocks;
  }

  /* Text nodes are concatenated, every formula counts as one character, a line
     break counts as one space, and whitespace runs collapse to one space. */
  function readBlock(element) {
    var raw = "";
    var pieces = [];
    var starts = [];
    (function walk(node) {
      for (var child = node.firstChild; child; child = child.nextSibling) {
        if (child.nodeType === 3) {
          starts.push(raw.length);
          raw += child.nodeValue;
          pieces.push({ node: child });
          continue;
        }
        if (child.nodeType !== 1 || isSkipped(child)) continue;
        var name = child.localName;
        if (name === "br" || name === "math") {
          starts.push(raw.length);
          raw += name === "br" ? " " : MATH_PLACEHOLDER;
          pieces.push({ unit: child, math: name === "math" });
          continue;
        }
        walk(child);
      }
    })(element);

    var text = "";
    var map = [];
    var index = 0;
    while (index < raw.length) {
      map.push(index);
      if (WS_CHAR.test(raw.charAt(index))) {
        do {
          index++;
        } while (index < raw.length && WS_CHAR.test(raw.charAt(index)));
        text += " ";
      } else {
        text += raw.charAt(index);
        index++;
      }
    }
    var lead = 0;
    while (lead < text.length && text.charAt(lead) === " ") lead++;
    var end = text.length;
    while (end > lead && text.charAt(end - 1) === " ") end--;
    return {
      element: element,
      pieces: pieces,
      starts: starts,
      rawLength: raw.length,
      text: text.slice(lead, end),
      map: map.slice(lead, end),
    };
  }

  function pieceEnd(model, index) {
    return index + 1 < model.starts.length ? model.starts[index + 1] : model.rawLength;
  }

  /* Wraps the text under [start, end) of one block. Text is wrapped piece by
     piece, because citations, formulas and footnotes sit between the pieces. */
  function wrapRange(model, start, end, category, number) {
    var from = model.map[start];
    var to = end < model.map.length ? model.map[end] : model.rawLength;
    var hits = [];
    for (var index = 0; index < model.pieces.length; index++) {
      if (pieceEnd(model, index) <= from || model.starts[index] >= to) continue;
      hits.push(index);
    }
    if (!hits.length) return;
    for (var position = hits.length - 1; position >= 0; position--) {
      var pieceIndex = hits[position];
      var piece = model.pieces[pieceIndex];
      var state = (pieceIndex === hits[0] ? " is-first" : "") + (pieceIndex === hits[hits.length - 1] ? " is-last" : "");
      if (!piece.node) {
        // A formula inside the range is highlighted as a whole, so it can open the note too.
        if (piece.math) {
          piece.unit.classList.add("pr-mark", "pr-mark-math", "pr-cat-" + category);
          if (pieceIndex === hits[0]) piece.unit.classList.add("is-first");
          if (pieceIndex === hits[hits.length - 1]) piece.unit.classList.add("is-last");
          piece.unit.setAttribute("data-note", String(number));
        }
        continue;
      }
      // Text inside an SVG label belongs to a graphic; an HTML mark there would make it vanish.
      if (!piece.node.parentElement || piece.node.parentElement.namespaceURI !== HTML_NS) continue;
      var pieceStart = model.starts[pieceIndex];
      var localStart = Math.max(from, pieceStart) - pieceStart;
      var localEnd = Math.min(to, pieceEnd(model, pieceIndex)) - pieceStart;
      if (localEnd <= localStart) continue;
      var mark = document.createElement("mark");
      mark.className = "pr-mark pr-cat-" + category + state;
      mark.setAttribute("data-note", String(number));
      mark.setAttribute("data-index", String(number));
      var selection = document.createRange();
      selection.setStart(piece.node, localStart);
      selection.setEnd(piece.node, localEnd);
      selection.surroundContents(mark);
    }
  }

  function locateNote(note, models, blockElements) {
    if (!note || typeof note.quote !== "string" || !note.quote) return null;
    var quote = note.quote;
    var start = Number(note.start);
    var end = Number(note.end);
    var block = Number(note.block);

    function search(index) {
      var model = models[index];
      if (!model) return null;
      if (model.text.slice(start, end) === quote) return { block: index, start: start, end: end };
      var at = model.text.indexOf(quote);
      return at === -1 ? null : { block: index, start: at, end: at + quote.length };
    }

    var found = block >= 0 && block < models.length ? search(block) : null;
    if (found) return found;
    if (note.block_id) {
      var element = document.getElementById("pr-" + note.block_id);
      var byId = element ? blockElements.indexOf(element) : -1;
      if (byId !== -1) {
        found = search(byId);
        if (found) return found;
      }
    }
    // A quote that occurs exactly once in the paper is safe to place wherever it is.
    var seen = 0;
    var unique = -1;
    var at = -1;
    for (var index = 0; index < models.length && seen < 2; index++) {
      at = models[index].text.indexOf(quote);
      if (at !== -1) {
        seen++;
        unique = index;
      }
    }
    if (seen !== 1) return null;
    at = models[unique].text.indexOf(quote);
    return { block: unique, start: at, end: at + quote.length };
  }

  function placeNotes(body, models, blockElements, notes) {
    var located = [];
    var unplaced = 0;
    notes.forEach(function (note, index) {
      var found = locateNote(note, models, blockElements);
      if (found) {
        located.push({ number: index + 1, note: note, block: found.block, start: found.start, end: found.end });
      } else {
        unplaced++;
      }
    });

    var byBlock = {};
    located.forEach(function (item) {
      (byBlock[item.block] = byBlock[item.block] || []).push(item);
    });
    Object.keys(byBlock).forEach(function (key) {
      var items = byBlock[key];
      items.sort(function (left, right) {
        return left.start - right.start;
      });
      // Later ranges are wrapped first, so the text nodes of earlier ones stay intact.
      for (var position = items.length - 1; position >= 0; position--) {
        var item = items[position];
        wrapRange(models[item.block], item.start, item.end, String(item.note.category || "method"), item.number);
      }
    });

    var anchors = [];
    located.forEach(function (item) {
      var element = blockElements[item.block];
      element.classList.add("has-note");
      var parent = element.parentElement;
      if (parent && parent.classList.contains("ltx_para")) parent.classList.add("has-note");
      // A caption lives in a figure: whatever holds it counts as annotated too.
      if (parent) {
        var holder = parent.closest("figure, li, td, th, blockquote");
        if (holder && holder !== body) holder.classList.add("has-note");
      }
      var segments = body.querySelectorAll('.pr-mark[data-note="' + item.number + '"]');
      var first = segments.length ? segments[0] : null;
      var spoken = null;
      for (var index = 0; index < segments.length && !spoken; index++) {
        if (!segments[index].classList.contains("pr-mark-math")) spoken = segments[index];
      }
      if (spoken) {
        spoken.setAttribute("id", "pr-note-" + item.number);
        spoken.setAttribute("tabindex", "0");
        spoken.setAttribute("role", "button");
        spoken.setAttribute("aria-haspopup", "dialog");
        spoken.setAttribute(
          "aria-label",
          "批注 " + item.number + "：" + (item.note.title_zh || item.note.category_zh || "")
        );
        var hidden = document.createElement("span");
        hidden.className = "visually-hidden";
        hidden.textContent = item.note.note_zh || "";
        spoken.appendChild(hidden);
      }
      anchors[item.number - 1] = spoken;
    });
    return { anchors: anchors, items: located, placed: located.length, unplaced: unplaced };
  }

  function buildPopover(controller) {
    var popover = document.createElement("section");
    popover.id = "prNotePopover";
    // Same material and structure as the News popover, so it is one of the site's existing surfaces.
    popover.className = "anchored-popover card home-liquid-card news-popover pr-note-popover";
    popover.setAttribute("role", "dialog");
    popover.setAttribute("aria-labelledby", "prNotePopoverTitle");
    popover.hidden = true;
    popover.inert = true;

    var warp = document.createElement("span");
    warp.className = "home-liquid-warp";
    warp.setAttribute("aria-hidden", "true");
    popover.appendChild(warp);

    var surface = document.createElement("div");
    surface.className = "home-liquid-body news-popover-surface";

    var header = document.createElement("header");
    header.className = "news-popover-header";
    var heading = document.createElement("div");
    var eyebrow = document.createElement("p");
    eyebrow.className = "popover-eyebrow";
    eyebrow.id = "prNotePopoverEyebrow";
    var title = document.createElement("h2");
    title.className = "news-popover-title";
    title.id = "prNotePopoverTitle";
    heading.appendChild(eyebrow);
    heading.appendChild(title);
    header.appendChild(heading);

    var closeButton = document.createElement("button");
    closeButton.type = "button";
    closeButton.className = "popover-close-btn";
    closeButton.setAttribute("aria-label", "关闭批注");
    closeButton.innerHTML =
      '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg>';
    closeButton.addEventListener("click", function () {
      controller.close(popover, true);
    });
    header.appendChild(closeButton);
    surface.appendChild(header);

    var scroll = document.createElement("div");
    scroll.className = "news-popover-scroll";
    var content = document.createElement("div");
    content.className = "pr-popover-content";
    scroll.appendChild(content);
    surface.appendChild(scroll);
    popover.appendChild(surface);
    document.body.appendChild(popover);
    return { element: popover, eyebrow: eyebrow, title: title, content: content };
  }

  function parseJson(text) {
    try {
      var value = JSON.parse(text);
      return value && typeof value === "object" ? value : {};
    } catch (error) {
      return {};
    }
  }

  function setText(element, value) {
    if (element) element.textContent = value == null ? "" : String(value);
  }

  function flash(element) {
    if (!element) return;
    element.classList.remove("is-flash");
    // Reading the offset width restarts the animation for a target flashed twice in a row.
    void element.offsetWidth;
    element.classList.add("is-flash");
    window.clearTimeout(element._prFlashTimer);
    element._prFlashTimer = window.setTimeout(function () {
      element.classList.remove("is-flash");
    }, 1600);
  }

  // Detached template contents stay inert. Only newly constructed, allowlisted
  // nodes can enter the page. No event attributes, CSS, forms or active embeds.
  function cleanArticle(raw, source) {
    const inert = document.createElement("template");
    inert.innerHTML = raw;
    const article = inert.content.querySelector("article.ltx_document, article");
    if (!article || !article.querySelector("p")) throw new Error("No arXiv article");
    const html = new Set("a abbr address b bdi bdo big blockquote br caption cite code dd del details dfn div dl dt em figcaption figure h1 h2 h3 h4 h5 h6 hr i img ins kbd li mark ol p pre q s samp section small span strike strong sub summary sup table tbody td tfoot th thead tr tt u ul var wbr".split(" "));
    const math = new Set("math semantics mrow mi mn mo ms mtext mspace mover munder munderover msub msup msubsup mfrac msqrt mroot mstyle merror mpadded mphantom menclose mtable mtr mtd mlabeledtr mmultiscripts mprescripts none".split(" "));
    const svg = new Set("svg g defs path circle ellipse line rect polygon polyline text tspan symbol use desc foreignObject".split(" "));
    const mathAttrs = new Set("alttext display mathvariant scriptlevel displaystyle lspace rspace stretchy fence symmetric largeop movablelimits accent accentunder linethickness numalign denomalign rowalign columnalign columnlines rowlines rowspan colspan notation".split(" "));
    const svgAttrs = new Set("viewBox preserveAspectRatio d fill fill-opacity stroke stroke-opacity stroke-width stroke-linecap stroke-linejoin stroke-dasharray fill-rule opacity x y x1 y1 x2 y2 cx cy r rx ry points text-anchor font-size font-style font-weight".split(" "));
    const skip = new Set("annotation annotation-xml iframe form script style link meta template noscript nav footer audio video input button embed".split(" "));
    const base = new URL(source);
    const own = base.pathname + "/";
    const fragment = document.createDocumentFragment();
    let count = 0;
    function safeURL(value, image) {
      if (!value || /[\\\x00-\x1f]/.test(value)) return "";
      if (!image && /^#[A-Za-z][\w.:-]*$/.test(value)) return "#pr-" + value.slice(1);
      try {
        const url = new URL(value, image && !value.includes("/") ? source + "/" : source);
        if (url.protocol !== "https:" || url.username || url.password) return "";
        if (image && (url.origin !== base.origin || !url.pathname.startsWith(own) || /%2f|%5c/i.test(url.pathname))) return "";
        if (!image && url.origin === base.origin && url.pathname === base.pathname && url.hash) return "#pr-" + url.hash.slice(1);
        return url.href;
      } catch (_) { return ""; }
    }
    function copy(parent, node, depth) {
      if (++count > 260000 || depth > 150) throw new Error("Article too complex");
      if (node.nodeType === 3) {
        parent.appendChild(document.createTextNode(node.nodeValue));
        return;
      }
      if (node.nodeType !== 1 || skip.has(node.localName) || node.matches(".ltx_listing_data,.ltx_TOC,.ltx_page_usage")) return;
      // LaTeXML sometimes typesets an entire abstract inside an SVG frame.
      // Rebuild its text as responsive HTML, without importing the SVG container.
      if (node.localName === "svg" && node.querySelector("foreignObject .ltx_p") && !node.closest("figure")) {
        const box = document.createElement("div");
        for (const child of node.querySelectorAll("foreignObject")) {
          for (const part of child.childNodes) copy(box, part, depth + 1);
        }
        const label = box.querySelector(".ltx_p");
        if (label && /^abstract$/i.test(label.textContent.trim())) {
          box.className = "ltx_abstract";
          const heading = document.createElement("h2");
          heading.className = "ltx_title_abstract";
          heading.textContent = "Abstract";
          label.replaceWith(heading);
        }
        parent.appendChild(box);
        return;
      }
      const tag = node.localName === "object" ? "img" : node.localName;
      const formula = math.has(tag);
      const graphic = svg.has(tag);
      let el = parent;
      if (formula || graphic || html.has(tag)) {
        const ns = formula ? "http://www.w3.org/1998/Math/MathML" : graphic ? "http://www.w3.org/2000/svg" : HTML_NS;
        el = document.createElementNS(ns, tag);
        const classes = Array.from(node.classList).filter(token => /^ltx_[\w-]{1,60}$/.test(token));
        if (classes.length) el.setAttribute("class", classes.join(" "));
        if (/^[A-Za-z][\w.:-]{0,200}$/.test(node.id)) el.id = "pr-" + node.id;
        if (tag === "img") {
          const src = safeURL(node.getAttribute(node.localName === "object" ? "data" : "src"), true);
          if (!src) return;
          el.alt = node.getAttribute("alt") || "";
          el.loading = "lazy";
          el.decoding = "async";
          el.referrerPolicy = "no-referrer";
          el.src = src;
        } else if (tag === "a") {
          const href = safeURL(node.getAttribute("href"), false);
          if (href) {
            el.setAttribute("href", href);
            if (!href.startsWith("#")) {
              el.target = "_blank";
              el.rel = "noopener noreferrer";
            }
          }
        } else if (tag === "use") {
          const ref = node.getAttribute("href") || node.getAttribute("xlink:href");
          if (/^#[A-Za-z][\w.:-]*$/.test(ref)) el.setAttribute("href", "#pr-" + ref.slice(1));
        }
        for (const {name, value} of node.attributes) {
          if ((formula && mathAttrs.has(name)) ||
              (graphic && name === "transform" && value.length < 2000 &&
                /^(?:(?:matrix|translate|scale|rotate|skewX|skewY)\([\d+.,eE\s-]+\)[ ,]*)+$/.test(value.trim())) ||
              (graphic && name === "overflow" && value === "visible" && tag === "foreignObject") ||
              (graphic && /^(width|height)$/.test(name) && /^\d{1,4}(?:\.\d+)?$/.test(value)) ||
              (graphic && svgAttrs.has(name) && !/url|[\\()]/i.test(value)) ||
              (/^(td|th)$/.test(tag) && /^(colspan|rowspan)$/.test(name) && /^\d{1,3}$/.test(value)) ||
              (/^(img|svg)$/.test(tag) && /^(width|height)$/.test(name) && /^\d{1,4}$/.test(value))) {
            el.setAttribute(name, value);
          }
        }
        if (graphic) {
          // LaTeXML uses only the inline paint override to distinguish outlines.
          for (const paint of ["fill", "stroke"]) {
            if (node.style.getPropertyValue(paint) === "none") el.setAttribute(paint, "none");
          }
        }
        parent.appendChild(el);
        if (tag === "img") return;
      }
      for (let child = node.firstChild; child; child = child.nextSibling) copy(el, child, depth + 1);
    }
    for (const child of article.childNodes) copy(fragment, child, 0);
    if (!fragment.querySelector("p")) throw new Error("Empty article");
    return fragment;
  }

  async function loadOriginal(body) {
    const url = body.dataset.source;
    if (!/^https:\/\/arxiv\.org\/html\/(?:\d{4}\.\d{4,5}|[a-z][a-z.-]+\/\d{7})(?:v\d+)?$/.test(url)) throw new Error("Unexpected source");
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 30000);
    try {
      const response = await fetch(url, {mode: "cors", credentials: "omit", referrerPolicy: "no-referrer", signal: abort.signal});
      if (!response.ok || new URL(response.url).origin !== "https://arxiv.org") throw new Error("HTML unavailable");
      const stream = response.body.getReader();
      const decoder = new TextDecoder();
      let size = 0;
      let raw = "";
      for (;;) {
        const {done, value} = await stream.read();
        if (done) break;
        size += value.length;
        if (size > 16000000) {
          abort.abort();
          throw new Error("Article too large");
        }
        raw += decoder.decode(value, {stream: true});
      }
      body.replaceChildren(cleanArticle(raw + decoder.decode(), response.url));
      document.getElementById("readerLoading").remove();
    } finally {
      clearTimeout(timer);
    }
  }

  async function initPaperReader() {
    var page = document.querySelector(".reader-page");
    var body = document.getElementById("paperBody");
    var source = document.getElementById("paperReaderData");
    var controller = window.HomepageAnchoredPopover;
    if (!page || !body || !source) return;

    var data = parseJson(source.textContent);
    var notes = Array.isArray(data.highlights) ? data.highlights : [];

    var total = notes.length;
    var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

    var scrim = document.getElementById("readerScrim");
    var openDrawer = "";

    function closeDrawers() {
      if (!openDrawer) return;
      var rail = document.getElementById(openDrawer === "left" ? "readerRailLeft" : "readerRailRight");
      if (rail) rail.classList.remove("is-open");
      var button = page.querySelector('.reader-rail-toggle[data-rail="' + openDrawer + '"]');
      if (button) button.setAttribute("aria-expanded", "false");
      if (scrim) scrim.classList.remove("is-open");
      openDrawer = "";
    }

    function toggleDrawer(rail) {
      if (openDrawer === rail) {
        closeDrawers();
        return;
      }
      closeDrawers();
      var element = document.getElementById(rail === "left" ? "readerRailLeft" : "readerRailRight");
      if (!element) return;
      element.classList.add("is-open");
      var button = page.querySelector('.reader-rail-toggle[data-rail="' + rail + '"]');
      if (button) button.setAttribute("aria-expanded", "true");
      if (scrim) scrim.classList.add("is-open");
      openDrawer = rail;
    }

    var railButtons = page.querySelectorAll(".reader-rail-toggle");
    for (var railIndex = 0; railIndex < railButtons.length; railIndex++) {
      railButtons[railIndex].addEventListener("click", function (event) {
        toggleDrawer(event.currentTarget.getAttribute("data-rail"));
      });
    }
    if (scrim) scrim.addEventListener("click", closeDrawers);

    var leftDrawerQuery = window.matchMedia("(max-width: 1239.98px)");
    var rightDrawerQuery = window.matchMedia("(max-width: 899.98px)");

    function syncDrawers() {
      if (openDrawer === "left" && !leftDrawerQuery.matches) closeDrawers();
      if (openDrawer === "right" && !rightDrawerQuery.matches) closeDrawers();
    }
    syncDrawers();
    if (leftDrawerQuery.addEventListener) leftDrawerQuery.addEventListener("change", syncDrawers);
    if (rightDrawerQuery.addEventListener) rightDrawerQuery.addEventListener("change", syncDrawers);

    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") closeDrawers();
    });
    if (body.dataset.source) {
      try {
        await loadOriginal(body);
      } catch (_) {
        const loading = document.getElementById("readerLoading");
        loading.querySelector("p").textContent = "暂时无法读取 arXiv HTML。你可以重试，或打开完整 PDF。";
        const button = document.getElementById("readerRetry");
        button.hidden = false;
        button.addEventListener("click", () => location.reload());
        document.getElementById("readerToc").textContent = "全文加载后显示章节";
        if (document.getElementById("readerNotes")) document.getElementById("readerNotes").open = true;
        for (const node of page.querySelectorAll(".reader-instructions,.reader-note-nav,.reader-focus-toggle")) node.hidden = true;
        return;
      }
    }

    // In LaTeXML figures these label dimensions are expressed in diagram
    // coordinates. Scale the text with its viewBox, never with the page font.
    for (const label of body.querySelectorAll("svg.ltx_picture foreignObject")) {
      const height = Number(label.getAttribute("height"));
      if (height > 0 && height < 15) {
        label.classList.add("pr-one-line");
        label.style.fontSize = Math.max(4, Math.min(11, height * 0.92)) + "px";
      }
    }

    // Some source diagrams overlap their own labels. Keep the text available
    // at a readable size on phones without duplicating it in the chapter list.
    for (const figure of body.querySelectorAll("figure.ltx_figure")) {
      const labels = figure.querySelectorAll("svg.ltx_picture foreignObject:not(foreignObject foreignObject)");
      if (labels.length < 8) continue;
      const details = document.createElement("details");
      details.className = "reader-diagram-text";
      const summary = document.createElement("summary");
      summary.textContent = "图中文字";
      const list = document.createElement("ul");
      for (const label of labels) {
        const text = label.textContent.replace(/\s+/g, " ").trim();
        if (!text) continue;
        const entry = document.createElement("li");
        entry.textContent = text;
        list.appendChild(entry);
      }
      if (list.children.length) {
        details.append(summary, list);
        figure.appendChild(details);
      }
    }

    // The LaTeX source of a formula is already on the element; showing it as a tooltip costs nothing.
    var maths = body.querySelectorAll("math[alttext]");
    for (var mathIndex = 0; mathIndex < maths.length; mathIndex++) {
      maths[mathIndex].setAttribute("title", maths[mathIndex].getAttribute("alttext"));
    }

    // A display equation wider than the column must scroll inside its own box. The wrapper holds
    // no paragraph, so it does not shift the numbering the notes are stored against.
    var equationTables = body.querySelectorAll("table.ltx_equationgroup");
    for (var equationIndex = 0; equationIndex < equationTables.length; equationIndex++) {
      var scroller = document.createElement("div");
      scroller.className = "reader-equation";
      equationTables[equationIndex].parentNode.insertBefore(scroller, equationTables[equationIndex]);
      scroller.appendChild(equationTables[equationIndex]);
    }

    var blockElements = collectBlocks(body);
    var models = notes.length ? blockElements.map(readBlock) : [];
    var placed = placeNotes(body, models, blockElements, notes);
    var anchors = placed.anchors;
    if (total && placed.placed < total) {
      document.getElementById("readerHint").textContent = "已定位 " + placed.placed + " / " + total + " 处批注。完整列表见文末。";
    }
    document.documentElement.setAttribute("data-paper-notes", placed.placed + "/" + total);

    var popoverParts = null;
    var openNumber = 0;
    var openKey = "";
    var openTimer = 0;
    var closeTimer = 0;
    var current = 0;

    function popover() {
      if (!popoverParts) {
        popoverParts = buildPopover(controller);
        popoverParts.element.addEventListener("pointerenter", function () {
          window.clearTimeout(closeTimer);
        });
        popoverParts.element.addEventListener("pointerleave", function () {
          scheduleClose();
        });
        popoverParts.element.addEventListener("homepage:popoverclose", function () {
          if (openNumber) setActive(openNumber, false);
          openNumber = 0;
          openKey = "";
        });
      }
      return popoverParts;
    }

    function scheduleClose() {
      window.clearTimeout(closeTimer);
      closeTimer = window.setTimeout(function () {
        if (popoverParts && controller.isOpen(popoverParts.element)) controller.close(popoverParts.element, false);
      }, CLOSE_DELAY);
    }

    function setActive(number, active) {
      var segments = body.querySelectorAll('.pr-mark[data-note="' + number + '"]');
      for (var index = 0; index < segments.length; index++) {
        segments[index].classList.toggle("is-active", active);
      }
    }

    function setCurrent(number) {
      if (!number || number === current) return;
      current = number;
      setText(document.getElementById("readerNoteCount"), number + " / " + total);
    }

    function clearContent(parts) {
      while (parts.content.firstChild) parts.content.removeChild(parts.content.firstChild);
    }

    function showNote(number, anchor) {
      var note = notes[number - 1] || {};
      if (!controller) return;
      var parts = popover();
      parts.eyebrow.textContent = (note.category_zh || "批注") + " · " + number + " / " + total;
      parts.title.textContent = note.title_zh || note.category_zh || "批注";
      parts.element.setAttribute("data-category", note.category || "");
      clearContent(parts);
      var text = document.createElement("p");
      text.className = "pr-popover-note";
      text.setAttribute("lang", "zh-CN");
      text.textContent = note.note_zh || "";
      parts.content.appendChild(text);
      if (note.quote_text || note.quote) {
        var quote = document.createElement("blockquote");
        quote.className = "pr-popover-quote";
        quote.setAttribute("lang", "en");
        quote.textContent = note.quote_text || note.quote;
        parts.content.appendChild(quote);
      }
      if (openNumber) setActive(openNumber, false);
      openNumber = number;
      openKey = String(number);
      controller.open(parts.element, anchor, { placement: "bottom-start" });
      setActive(number, true);
      setCurrent(number);
    }

    function showFootnote(element) {
      if (!controller) return;
      var parts = popover();
      var content = element.querySelector(".ltx_note_content");
      parts.eyebrow.textContent = "脚注";
      parts.title.textContent = "Footnote";
      parts.element.removeAttribute("data-category");
      clearContent(parts);
      var holder = document.createElement("div");
      holder.className = "pr-popover-footnote";
      if (content) {
        // The mark is repeated inside the note; it already sits next to the popover.
        for (var child = content.firstChild; child; child = child.nextSibling) {
          if (child.nodeType === 1 && (child.classList.contains("ltx_note_mark") || child.classList.contains("ltx_tag"))) continue;
          holder.appendChild(child.cloneNode(true));
        }
      }
      parts.content.appendChild(holder);
      if (openNumber) setActive(openNumber, false);
      openNumber = 0;
      openKey = "footnote";
      controller.open(parts.element, element, { placement: "bottom-start" });
    }

    function targetFor(node) {
      var element = node && node.closest ? node.closest(".pr-mark, .ltx_note") : null;
      if (!element || !body.contains(element)) return null;
      if (element.classList.contains("ltx_note")) return { key: "footnote", element: element, number: 0 };
      var number = Number(element.getAttribute("data-note"));
      return number ? { key: String(number), element: element, number: number } : null;
    }

    function reveal(target) {
      if (target.key === "footnote") showFootnote(target.element);
      else showNote(target.number, target.element);
    }

    function openFrom(event) {
      var target = targetFor(event.target);
      if (!target) return;
      // A citation or reference inside a highlighted sentence keeps its own behaviour.
      if (event.target.closest && event.target.closest("a[href]")) return;
      // Opening is all a tap does. Closing is left to the popover's own button, to a tap
      // elsewhere and to Escape, which the popover controller already handles. A tap
      // focuses the note first and clicks it right after, so toggling here would close
      // the popover the focus had just opened.
      event.preventDefault();
      window.clearTimeout(openTimer);
      window.clearTimeout(closeTimer);
      if (openKey === target.key && popoverParts && controller.isOpen(popoverParts.element)) return;
      reveal(target);
    }

    function hoverIn(event) {
      if (event.pointerType === "touch") return;
      var target = targetFor(event.target);
      if (!target || target.element.contains(event.relatedTarget)) return;
      window.clearTimeout(closeTimer);
      if (openKey === target.key && popoverParts && controller.isOpen(popoverParts.element)) return;
      window.clearTimeout(openTimer);
      openTimer = window.setTimeout(function () {
        reveal(target);
      }, OPEN_DELAY);
    }

    function hoverOut(event) {
      if (event.pointerType === "touch") return;
      var target = targetFor(event.target);
      if (!target || target.element.contains(event.relatedTarget)) return;
      scheduleClose();
    }

    body.addEventListener("pointerover", hoverIn);
    body.addEventListener("pointerout", hoverOut);
    body.addEventListener("click", openFrom);
    body.addEventListener("focusin", function (event) {
      var target = targetFor(event.target);
      if (!target) return;
      window.clearTimeout(closeTimer);
      window.clearTimeout(openTimer);
      reveal(target);
    });
    body.addEventListener("focusout", function (event) {
      var target = targetFor(event.target);
      if (!target) return;
      if (event.relatedTarget && popoverParts && popoverParts.element.contains(event.relatedTarget)) return;
      scheduleClose();
    });

    var footnotes = body.querySelectorAll(".ltx_note");
    for (var noteIndex = 0; noteIndex < footnotes.length; noteIndex++) {
      footnotes[noteIndex].setAttribute("tabindex", "0");
      footnotes[noteIndex].setAttribute("role", "button");
      footnotes[noteIndex].setAttribute("aria-label", "查看脚注");
    }

    function scrollIntoReadingView(element) {
      element.scrollIntoView({ block: "center", behavior: reduceMotion.matches ? "auto" : "smooth" });
    }

    function goTo(number) {
      if (!number || !total) return;
      var anchor = anchors[number - 1];
      var target = anchor;
      if (!target) {
        const list = document.getElementById("readerNotes");
        list.open = true;
        target = list.querySelectorAll("[data-category]")[number - 1];
      }
      if (target) {
        scrollIntoReadingView(target);
        // The paragraph flashes, because an animation on the highlight itself would wash out its tint.
        flash(target.closest(".ltx_para, figure, li, td, th, blockquote, .ltx_p") || target);
      }
      setCurrent(number);
      closeDrawers();
    }

    var nextButton = document.getElementById("readerNextNote");
    var prevButton = document.getElementById("readerPrevNote");
    if (nextButton) nextButton.addEventListener("click", function () { goTo(current < total ? current + 1 : 1); });
    if (prevButton) prevButton.addEventListener("click", function () { goTo(current > 1 ? current - 1 : total); });

    var trackFrame = 0;

    function trackReading() {
      trackFrame = 0;
      var line = window.innerHeight * 0.5;
      var best = 0;
      for (var index = 0; index < anchors.length; index++) {
        var anchor = anchors[index];
        if (!anchor) continue;
        if (anchor.getBoundingClientRect().top > line) break;
        best = index + 1;
      }
      if (best) setCurrent(best);
    }

    function scheduleTrack() {
      if (trackFrame) return;
      trackFrame = window.requestAnimationFrame(trackReading);
    }

    window.addEventListener("scroll", scheduleTrack, { passive: true });
    trackReading();

    // Each note's number hangs in the margin beside the line the note starts on.
    var gutterQuery = window.matchMedia("(min-width: 641px)");

    function placeBadges() {
      if (!gutterQuery.matches) return;
      var lastTop = {};
      for (var badgeIndex = 0; badgeIndex < placed.items.length; badgeIndex++) {
        var item = placed.items[badgeIndex];
        var anchor = anchors[item.number - 1];
        var block = blockElements[item.block];
        // A paragraph inside a table cell has no margin to hang a number in.
        if (!anchor || !block || block.closest("td, th")) continue;
        var badge = block.querySelector(':scope > .pr-badge[data-note="' + item.number + '"]');
        if (!badge) {
          badge = document.createElement("span");
          badge.className = "pr-badge pr-cat-" + String(item.note.category || "method");
          badge.setAttribute("data-note", String(item.number));
          badge.setAttribute("aria-hidden", "true");
          badge.textContent = String(item.number);
          block.appendChild(badge);
        }
        var top = anchor.getBoundingClientRect().top - block.getBoundingClientRect().top;
        // Two notes that start on the same line stack their numbers instead of overlapping.
        var key = String(item.block);
        if (lastTop[key] !== undefined && top < lastTop[key] + 19) top = lastTop[key] + 19;
        lastTop[key] = top;
        badge.style.top = top + "px";
      }
    }
    // A formula never wraps. The few that are wider than the column get a scroller of their own,
    // so they stay readable instead of being cut off; all other formulas are left untouched.
    function markWideFormulas() {
      var formulaElements = body.querySelectorAll("math");
      for (var formulaIndex = 0; formulaIndex < formulaElements.length; formulaIndex++) {
        var formula = formulaElements[formulaIndex];
        if (formula.getAttribute("display") === "block") continue;
        var container = formula.closest("p, figcaption, .ltx_p, li, td, th");
        formula.classList.toggle("pr-wide", Boolean(container) && formula.getBoundingClientRect().width > container.clientWidth + 1);
      }
    }

    function relayout() {
      placeBadges();
      markWideFormulas();
    }
    relayout();
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(relayout);
    var layoutFrame = 0;
    window.addEventListener("resize", function () {
      if (layoutFrame) return;
      layoutFrame = window.requestAnimationFrame(function () {
        layoutFrame = 0;
        relayout();
      });
    });

    function buildToc() {
      var list = document.getElementById("readerToc");
      if (!list) return;
      var headings = body.querySelectorAll(".ltx_title_abstract, h2, h3, h4");
      var topLevels = body.querySelectorAll("h2").length;
      var depthLimit = topLevels > 14 ? 2 : headings.length <= 24 ? 4 : 3;
      var currentList = { level: 2, list: list, parent: null };

      for (var index = 0; index < headings.length; index++) {
        var heading = headings[index];
        var level = heading.matches(".ltx_title_abstract") ? 2 : Number(heading.tagName.charAt(1));
        if (level > depthLimit) continue;
        var label = heading.textContent.replace(/\s+/g, " ").trim();
        if (!label) continue;
        while (level < currentList.level) currentList = currentList.parent;
        if (level > currentList.level) {
          var nested = document.createElement("ul");
          var last = currentList.list.lastElementChild || currentList.list.appendChild(document.createElement("li"));
          last.appendChild(nested);
          currentList = { level: level, list: nested, parent: currentList };
        }
        var item = document.createElement("li");
        var button = document.createElement("button");
        button.type = "button";
        button.className = "reader-toc-link";
        button.setAttribute("data-level", String(level));
        button.textContent = label;
        button.title = label;
        button.addEventListener("click", function (event) {
          var target = event.currentTarget._prHeading;
          scrollIntoReadingView(target);
          flash(target);
          closeDrawers();
        });
        button._prHeading = heading;
        item.appendChild(button);
        currentList.list.appendChild(item);
      }
      if (!list.children.length) {
        list.textContent = "原文未标注章节";
      }
    }
    buildToc();
    const contents = Array.from(page.querySelectorAll(".reader-toc-link"));
    if ("IntersectionObserver" in window && contents.length) {
      const syncSection = () => {
        const active = contents.filter(b => b._prHeading.getBoundingClientRect().top <= innerHeight * .38).pop() || contents[0];
        for (const link of contents) {
          if (link === active) link.setAttribute("aria-current", "location");
          else link.removeAttribute("aria-current");
        }
        const list = document.getElementById("readerToc");
        if (active.offsetTop < list.scrollTop || active.offsetTop + active.offsetHeight > list.scrollTop + list.clientHeight) {
          list.scrollTop = active.offsetTop - list.clientHeight / 3;
        }
      };
      const observer = new IntersectionObserver(syncSection, {rootMargin: "0px 0px -62% 0px"});
      contents.forEach(link => observer.observe(link._prHeading));
      syncSection();
    }

    // References are kept out of the way until asked for.
    var bibliography = body.querySelector(".ltx_bibliography");
    if (bibliography) {
      var references = bibliography.querySelectorAll(".ltx_bibitem").length;
      var bibToggle = document.createElement("button");
      bibToggle.type = "button";
      bibToggle.className = "btn reader-bib-toggle";
      bibToggle.setAttribute("aria-expanded", "false");
      var bibCount = references ? " (" + references + ")" : "";
      bibToggle.textContent = "展开参考文献" + bibCount;
      bibToggle.addEventListener("click", function () {
        var open = bibliography.classList.toggle("is-open");
        bibToggle.setAttribute("aria-expanded", open ? "true" : "false");
        bibToggle.textContent = (open ? "收起参考文献" : "展开参考文献") + bibCount;
      });
      body.addEventListener("click", function (event) {
        const link = event.target.closest('a[href^="#pr-"]');
        if (!link) return;
        const target = document.getElementById(link.hash.slice(1));
        if (target && bibliography.contains(target) && !bibliography.classList.contains("is-open")) bibToggle.click();
      });
      var bibHeading = bibliography.querySelector("h2");
      if (bibHeading && bibHeading.parentElement === bibliography) bibHeading.insertAdjacentElement("afterend", bibToggle);
      else bibliography.insertBefore(bibToggle, bibliography.firstChild);
    }

    var focusToggle = document.getElementById("readerFocusToggle");
    if (focusToggle) {
      focusToggle.addEventListener("click", function () {
        var on = page.classList.toggle("is-focus");
        focusToggle.setAttribute("aria-pressed", on ? "true" : "false");
      });
    }

    document.addEventListener("keydown", function (event) {
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
      var target = event.target;
      if (target && (/^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName) || target.isContentEditable)) return;
      if (!total) return;
      if (event.key !== "j" && event.key !== "k") return;
      event.preventDefault();
      if (event.key === "j") goTo(current < total ? current + 1 : 1);
      else goTo(current > 1 ? current - 1 : total);
    });

    var deepLink = /pr-note-(\d+)/.exec(window.location.hash || "");
    if (deepLink && Number(deepLink[1]) <= total) {
      window.setTimeout(function () {
        goTo(Number(deepLink[1]));
        var anchor = anchors[Number(deepLink[1]) - 1];
        if (anchor) reveal(targetFor(anchor));
      }, 60);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initPaperReader, { passive: true });
  } else {
    initPaperReader();
  }
})();
