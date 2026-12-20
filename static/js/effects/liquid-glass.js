"use strict";
(() => {
  // Backdrop URL filters are implemented in Blink. Other engines keep the
  // same CSS bevel and a single native backdrop blur.
  if (!(window.chrome || navigator.userAgentData?.brands.some(b => b.brand === "Chromium")) ||
      !window.ResizeObserver ||
      !CSS.supports("backdrop-filter", "url(#lens)") ||
      navigator.deviceMemory <= 2 || navigator.hardwareConcurrency <= 2) return;

  const desktop = matchMedia("(min-width: 801px) and (hover: hover) and (pointer: fine)");
  const simplify = matchMedia("(prefers-reduced-transparency: reduce), (prefers-contrast: more), (forced-colors: active)");
  const ns = "http://www.w3.org/2000/svg";
  function svgNode(parent, tag, attributes) {
    const node = document.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    parent.appendChild(node);
    return node;
  }

  // Inverse ray map for a rounded bevel. The red/green channels encode a
  // sample along the inward normal. The centre stays neutral. Rasterize only
  // a quadrant at half resolution and mirror it, once per settled size.
  function lensMap(width, height, radius) {
    const canvas = document.createElement("canvas");
    const w = canvas.width = 2 * Math.ceil(width / 4);
    const h = canvas.height = 2 * Math.ceil(height / 4);
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    const pixels = ctx.createImageData(w, h);
    const rgba = new Uint32Array(pixels.data.buffer);
    rgba.fill(0xff808080);
    const bevel = Math.min(15, radius * .6);
    for (let y = 0; y < h / 2; y++) {
      const top = (y + .5) * height / h;
      const dy = Math.max(0, radius - top);
      for (let x = 0; x < w / 2; x++) {
        const left = (x + .5) * width / w;
        if (top > bevel && left > radius) break;
        const dx = Math.max(0, radius - left);
        const length = Math.sqrt(dx * dx + dy * dy);
        if (length <= radius - bevel) continue;
        const slope = Math.min(1, (length - radius + bevel) / bevel);
        const bend = 126 * slope * slope / length;
        const r = Math.round(dx * bend);
        const g = Math.round(dy * bend) * 256;
        const near = y * w, far = (h - 1 - y) * w;
        rgba[near + x] += r + g;
        rgba[near + w - 1 - x] += g - r;
        rgba[far + x] += r - g;
        rgba[far + w - 1 - x] -= r + g;
      }
    }
    ctx.putImageData(pixels, 0, 0);
    return canvas.toDataURL();
  }

  let root, nextId = 0;
  const lenses = new Map();
  function clear(card) {
    lenses.get(card)?.filter.remove();
    lenses.delete(card);
    card.style.removeProperty("--rim-lens");
  }
  function fit(card, width, height) {
    if (!width || !height || width * height > 320000) return clear(card);
    const radius = Math.min(width / 2, height / 2, parseFloat(getComputedStyle(card).borderTopLeftRadius));
    const size = [width, height, radius].join("/");
    if (lenses.get(card)?.size === size) return;
    const map = lensMap(width, height, radius);
    if (!map) return;
    clear(card);
    const id = "rim-lens-" + ++nextId;
    const bounds = { x: 0, y: 0, width: "100%", height: "100%" };
    const filter = svgNode(root, "filter", { ...bounds, id, "color-interpolation-filters": "sRGB" });
    // Percentage primitive sizes resolve against the SVG viewport in Blink.
    // Use CSS pixels so the map lines up with the border box at every DPR.
    svgNode(filter, "feImage", { x: 0, y: 0, width, height, href: map, preserveAspectRatio: "none", result: "normals" });
    svgNode(filter, "feDisplacementMap", {
      in: "SourceGraphic", in2: "normals", xChannelSelector: "R", yChannelSelector: "G",
      scale: card.classList.contains("nav-island") ? 54 : 76
    });
    lenses.set(card, { filter, size });
    card.style.setProperty("--rim-lens", "url(#" + id + ")");
  }

  // No scroll, frame or pointer handlers. Document cards and long lists keep
  // the cheaper CSS surface. Coalesce resize events before rebuilding maps.
  const pending = new Map();
  let timer;
  const observer = new ResizeObserver(entries => {
    for (const {target, borderBoxSize} of entries) {
      const box = borderBoxSize?.[0];
      if (box) pending.set(target, box);
    }
    clearTimeout(timer);
    timer = setTimeout(() => {
      for (const [card, box] of pending) fit(card, Math.round(box.inlineSize), Math.round(box.blockSize));
      pending.clear();
    }, 140);
  });
  function sync() {
    if (desktop.matches && !simplify.matches) {
      if (root) return;
      root = svgNode(document.body, "svg", { width: 0, height: 0, "aria-hidden": "true" });
      root.style.position = "absolute";
      for (const card of document.querySelectorAll(".home-liquid-card:not(.anchored-popover):not(.nav-mobile-panel)")) {
        observer.observe(card, {box: "border-box"});
      }
    } else if (root) {
      observer.disconnect();
      clearTimeout(timer);
      pending.clear();
      lenses.forEach((_, card) => clear(card));
      root.remove();
      root = null;
    }
  }
  desktop.addEventListener("change", sync);
  simplify.addEventListener("change", sync);
  sync();
})();
