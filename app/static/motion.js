/* Small movements that say what changed (theme.css, "Motion"): counts that changed since this browser last saw
   them count up; the page's main button leans a little toward the pointer; dashboard cards light up under it;
   a form that takes a while shows it's working. Nothing here runs with reduced motion asked for, and none of it
   is needed to use the page. Page slides are set up in side-head.js, which runs before the page is drawn. */
(function () {
  "use strict";
  var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var fine = window.matchMedia("(hover: hover) and (pointer: fine)").matches;

  // ---- counts: from the number last seen here to the new one, digits in fixed widths (no jump, no jiggle) ----
  var SEL = ".stats b, .t-n b, .ws-stats dd", nums = document.querySelectorAll(SEL);
  if (nums.length) {
    var KEY = "vaundro:n:" + location.pathname, seen = {}, now = {};
    try { seen = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (e) { seen = {}; }
    nums.forEach(function (el, i) {
      var text = el.textContent.trim();
      if (!/^\d+$/.test(text)) return;
      // Keyed by the card's link, so a card that moved up the list still finds its old count.
      var box = el.closest("li, tr, article, dl, section"), ref = box && box.querySelector("a[href]");
      var id = ref ? ref.getAttribute("href") + ":" + Array.prototype.indexOf.call(box.querySelectorAll(SEL), el) : "#" + i;
      var to = +text, from = seen[id];
      now[id] = to;
      if (still || typeof from !== "number" || from === to) return;
      var t0 = null, ms = Math.min(700, 250 + 30 * Math.abs(to - from));
      el.textContent = String(from);
      requestAnimationFrame(function step(t) {
        if (t0 === null) t0 = t;
        var k = Math.min(1, (t - t0) / ms), e = 1 - Math.pow(1 - k, 3);
        el.textContent = k < 1 ? String(Math.round(from + (to - from) * e)) : text;
        if (k < 1) requestAnimationFrame(step);
      });
    });
    try { localStorage.setItem(KEY, JSON.stringify(now)); } catch (e) { /* storage blocked: no count-up */ }
  }

  // ---- the page's main button leans toward the pointer: at most 6px, desktop only ----
  if (!still && fine) {
    document.querySelectorAll("[data-magnetic]").forEach(function (b) {
      b.addEventListener("pointermove", function (e) {
        var r = b.getBoundingClientRect();
        var x = (e.clientX - r.left - r.width / 2) * 0.2, y = (e.clientY - r.top - r.height / 2) * 0.3;
        var cap = function (v) { return Math.max(-6, Math.min(6, v)); };
        b.style.translate = cap(x).toFixed(1) + "px " + cap(y).toFixed(1) + "px";
      });
      b.addEventListener("pointerleave", function () { b.style.translate = ""; });
    });

    // ---- dashboard cards: a soft light under the pointer ----
    var lit = null, frame = 0, px = 0, py = 0;
    document.addEventListener("pointermove", function (e) {
      lit = e.target.closest && e.target.closest(".project-card, .tool");
      px = e.clientX; py = e.clientY;
      if (!lit || frame) return;
      frame = requestAnimationFrame(function () {
        frame = 0;
        if (!lit) return;
        var r = lit.getBoundingClientRect();
        lit.style.setProperty("--mx", (px - r.left) + "px");
        lit.style.setProperty("--my", (py - r.top) + "px");
      });
    }, { passive: true });
  }

  // ---- a slow form shows it's working, within the 400 ms people wait before thinking it's broken ----
  document.addEventListener("submit", function (e) {
    var f = e.target;
    if (e.defaultPrevented || f.target || (f.getAttribute("method") || "get").toLowerCase() !== "post") return;
    var b = e.submitter && f.contains(e.submitter) ? e.submitter : f.querySelector("button:not([type=button])");
    if (!b) return;
    var t = setTimeout(function () { b.setAttribute("aria-busy", "true"); }, 300);
    setTimeout(function () { clearTimeout(t); b.removeAttribute("aria-busy"); }, 15000);  // a download keeps the page
  });
  window.addEventListener("pageshow", function (e) {  // back to a page kept in memory: nothing is still sending
    if (e.persisted) document.querySelectorAll("[aria-busy=true]").forEach(function (b) { b.removeAttribute("aria-busy"); });
  });
})();
