"use strict";
(() => {
  // The gradient already has a soft falloff. Moving a painted disk costs much
  // less than blurring it again, especially at high device pixel ratios.
  function start() {
    const field = document.querySelector(".home-lightfield");
    if (!field) return;
    // Centre (% of viewport), diameter, density, period. A different phase and
    // trajectory per spot keeps them drifting even when the pointer is idle.
    const spots = [
      [14, 26, 610, .32, 39], [40, 13, 540, .30, 47],
      [84, 32, 570, .23, 53], [18, 81, 490, .16, 43],
      [81, 76, 590, .17, 59], [52, 54, 430, .25, 37]
    ];
    for (const [i, [x, y, size, density, period]] of spots.entries()) {
      const spot = document.createElement("span");
      spot.className = "home-lightspot";
      const prefix = "--lightfield-" + (i + 1);
      const style = spot.style;
      style.left = x + "%";
      style.top = y + "%";
      style.width = "min(" + size + "px, 116vmin)";
      style.setProperty("--spot-opacity", density);
      for (const channel of ["a", "b", "c"]) {
        style.setProperty("--spot-" + channel, "var(" + prefix + "-" + channel + "-rgb)");
      }
      style.animationDuration = period + "s";
      style.animationDelay = -Math.random() * period + "s";
      if (i % 2) style.animationDirection = "reverse";
      field.appendChild(spot);
    }
    const sync = () => field.classList.toggle("paused", document.hidden);
    document.addEventListener("visibilitychange", sync);
    sync();
  }
  if (window.requestIdleCallback) window.requestIdleCallback(start, { timeout: 480 });
  else window.setTimeout(start, 180);
})();
