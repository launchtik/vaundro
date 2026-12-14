/* Home page only: hand-drawn touches between the sections, in the page's blue.
   - How it works: a dotted thread runs from each step to the next one's number. On a wide
     screen it runs down the steps column; on a phone it runs sideways from card to card,
     following the swipe. Between those widths the steps sit above their screens, so there
     is no thread.
   - Between the other sections, a small drawing sits in the space above each section's
     label, with a dotted thread that ends in an arrow on the label's blue square:
     a magnifier over a transcript (AI), a padlock (Privacy), a moving truck with files
     (Imports), a terminal (MCP and API), a price tag on a string (Pricing), a speech
     bubble (Questions) and a paper plane (Get started).
   Everything here is decoration: aria-hidden, no pointer events, no animation of its own.
   The drawings are there before you scroll to them, to lead the eye on: each sits in its
   section, outside the content that fades in as the section comes up (style.css,
   "Full-screen sections"), so it never fades. The How it works thread fades with the steps. A drawing shrinks to fit the space it has, and is left out
   where even the smallest size wouldn't fit. Without JavaScript nothing is drawn. */
(function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg";
  var order = ["workflow", "ai", "privacy", "migrate", "developers", "pricing", "faq", "waitlist"];
  var wide = window.matchMedia("(min-width: 961px)");
  var phone = window.matchMedia("(max-width: 600px)");
  if (!document.getElementById("workflow")) return;
  document.documentElement.classList.add("ga"); // style.css makes room above the labels

  /* ---------- Pieces ---------- */
  function n(v) { return Math.round(v * 10) / 10; }
  function path(d, cls, extra) { return '<path class="' + cls + '" d="' + d + '"' + (extra || "") + "/>"; }
  function dots(d) { return path(d, "ga-dot"); }
  function arrow(x, y, ang) {
    var a = 9, s = 0.55;
    return path("M" + n(x - a * Math.cos(ang - s)) + " " + n(y - a * Math.sin(ang - s)) + " L" + n(x) + " " + n(y) +
      " L" + n(x - a * Math.cos(ang + s)) + " " + n(y - a * Math.sin(ang + s)), "ga-line ga-head");
  }
  // From (x0, y0) down to just above the label's square at (0, 0), ending in an arrow.
  function thread(x0, y0, bend) {
    return dots("M" + n(x0) + " " + n(y0) + " C" + n(x0 - 10) + " " + n(y0 + 60) + ", " + n(bend) + " -70, 0 -14") +
      arrow(0, -14, Math.PI / 2 + 0.45);
  }

  /* ---------- The drawings between sections ----------
     Coordinates: (0, 0) is the centre of the next section's label square, y grows down,
     so the drawing is at negative y. T is the top of the free space above the label (the
     bottom of the section before, plus a little room) and B the bottom (just above the
     label). w and h are the room a drawing needs at full size. */
  var art = {
    // How it works -> AI analysis: a magnifier over a transcript page
    ai: { w: 300, h: 165, draw: function () {
      var ox = 196, oy = -152;
      return '<g transform="translate(' + ox + " " + oy + ')">' +
        '<rect class="ga-line ga-bg" x="0" y="0" width="64" height="82" rx="2"/>' +
        path("M10 14h40 M10 24h32 M10 34h40 M10 60h30 M10 70h38", "ga-thin") +
        '<rect class="ga-soft" x="7" y="40" width="48" height="10"/>' + path("M10 45h42", "ga-line") +
        '<circle class="ga-line ga-lens" cx="56" cy="46" r="19"/>' + path("M70 60 L88 78", "ga-line ga-handle") + "</g>" +
        thread(ox + 90, oy + 84, 50);
    } },
    // AI analysis -> Privacy: the thread passes through a padlock
    privacy: { w: 280, h: 120, draw: function (T, B) {
      var x0 = 256, lx = 146, ly = (T + B) / 2;
      return dots("M" + x0 + " " + n(T) + " C" + (x0 + 10) + " " + n(T + 60) + ", " + (lx + 40) + " " + n(ly - 40) + ", " + (lx + 2) + " " + n(ly - 18)) +
        path("M" + (lx - 9) + " " + n(ly - 2) + " V" + n(ly - 10) + " A9 9 0 0 1 " + (lx + 9) + " " + n(ly - 10) + " V" + n(ly - 2), "ga-line") +
        '<rect class="ga-line ga-bg" x="' + (lx - 14) + '" y="' + n(ly - 2) + '" width="28" height="22" rx="3" transform="rotate(-6 ' + lx + " " + n(ly + 9) + ')"/>' +
        path("M" + lx + " " + n(ly + 6) + " v6", "ga-line") +
        dots("M" + (lx - 4) + " " + n(ly + 24) + " C" + (lx - 20) + " " + n(ly + 60) + ", 30 -50, 0 -14") + arrow(0, -14, Math.PI / 2 + 0.3);
    } },
    // Privacy -> Imports: a moving truck carrying files, driving left, with puffs behind
    migrate: { w: 540, h: 175, draw: function (T, B) {
      var ox = 356, oy = Math.min(T + (B - T - 165) * 0.3, -165);
      var truck = '<rect class="ga-line ga-bg" x="0" y="12" width="92" height="46" rx="2"/>' +
        path("M92 28 H114 L126 44 V58 H92Z", "ga-line ga-bg") + path("M98 32 H112 L120 42 H98Z", "ga-line") +
        '<g transform="rotate(-10 22 8)"><rect class="ga-line ga-bg" x="12" y="-6" width="20" height="24"/>' + path("M16 2h12 M16 8h9", "ga-thin") + "</g>" +
        '<g transform="rotate(9 50 6)"><rect class="ga-line ga-bg" x="40" y="-8" width="20" height="24"/>' + path("M44 0h12 M44 6h8", "ga-thin") + "</g>" +
        path("M10 30h30 M10 40h22", "ga-thin") +
        '<circle class="ga-line ga-bg" cx="24" cy="60" r="9"/><circle class="ga-line ga-bg" cx="106" cy="60" r="9"/>';
      return '<g transform="translate(' + (ox + 126) + " " + n(oy) + ') scale(-1 1)">' + truck + "</g>" +
        '<circle class="ga-thin" cx="' + (ox + 140) + '" cy="' + n(oy + 54) + '" r="5"/>' +
        '<circle class="ga-thin" cx="' + (ox + 154) + '" cy="' + n(oy + 48) + '" r="7"/>' +
        '<circle class="ga-thin" cx="' + (ox + 172) + '" cy="' + n(oy + 44) + '" r="4"/>' +
        thread(ox - 6, oy + 70, 120);
    } },
    // Imports -> MCP and API: a terminal running the MCP server
    developers: { w: 350, h: 150, draw: function () {
      var ox = 176, oy = -142;
      return '<g transform="translate(' + ox + " " + oy + ')">' +
        '<rect class="ga-line ga-bg" x="0" y="0" width="170" height="80" rx="6"/>' + path("M0 18 H170", "ga-line") +
        '<circle class="ga-line" cx="12" cy="9" r="3"/><circle class="ga-line" cx="23" cy="9" r="3"/><circle class="ga-line" cx="34" cy="9" r="3"/>' +
        '<text class="ga-type" x="10" y="40">$ vaundro-mcp</text>' +
        '<text class="ga-type ga-quiet" x="10" y="60">› search "pause"</text>' +
        '<rect class="ga-fill" x="128" y="50" width="8" height="13"/></g>' +
        thread(ox + 4, oy + 84, 30);
    } },
    // MCP and API -> Pricing: a price tag hanging on a string
    pricing: { w: 430, h: 105, draw: function (T) {
      var x0 = 416, tx = 116, ty = -58;
      return dots("M" + x0 + " " + n(T) + " C" + (x0 - 20) + " " + n(T + 90) + ", " + (tx + 120) + " " + (ty - 70) + ", " + (tx + 6) + " " + (ty - 6)) +
        '<g transform="rotate(-14 ' + tx + " " + ty + ") translate(" + tx + " " + ty + ") scale(1.5) translate(" + (-tx) + " " + (-ty) + ')">' +
        path("M" + tx + " " + ty + " l14 -12 h34 v24 h-34 z", "ga-line ga-bg") +
        '<circle class="ga-line" cx="' + (tx + 12) + '" cy="' + ty + '" r="2.6"/>' +
        path("M" + (tx + 24) + " " + (ty - 3) + " h16 M" + (tx + 24) + " " + (ty + 4) + " h10", "ga-thin") + "</g>";
    } },
    // Pricing -> Questions: a speech bubble whose tail turns into the thread
    faq: { w: 370, h: 135, draw: function (T, B) {
      var cx = 326, w = 84, h = 44, cy = Math.min(T + Math.max(30, (B - T) * 0.38), -96);
      var l = cx - w / 2, r = cx + w / 2, t = cy - h / 2, b = cy + h / 2;
      return path("M" + (l + 14) + " " + n(t) + " H" + (r - 14) + " Q" + r + " " + n(t) + " " + r + " " + n(t + 14) +
        " V" + n(b - 14) + " Q" + r + " " + n(b) + " " + (r - 14) + " " + n(b) + " H" + (l + 30) + " L" + (l + 6) + " " + n(b + 16) +
        " L" + (l + 14) + " " + n(b) + " Q" + l + " " + n(b) + " " + l + " " + n(b - 14) + " V" + n(t + 14) + " Q" + l + " " + n(t) + " " + (l + 14) + " " + n(t) + "Z", "ga-line ga-bg") +
        path("M" + (cx - 14) + " " + n(cy) + " h0 M" + cx + " " + n(cy) + " h0 M" + (cx + 14) + " " + n(cy) + " h0", "ga-line ga-dots3") +
        dots("M" + (l + 4) + " " + n(b + 22) + " C" + (cx - 120) + " " + n(cy + 90) + ", 60 -60, 0 -14") + arrow(0, -14, Math.PI / 2 + 0.5);
    } },
    // Questions -> Get started: a paper plane on a looping trail
    waitlist: { w: 500, h: 170, draw: function (T, B) {
      var x0 = 6, y0 = T + 10, px = 466, py = -30, lx = 226, ly = Math.min((T + B) / 2 - 10, -95);
      return dots("M" + x0 + " " + n(y0) + " C" + (x0 + 60) + " " + n(y0 + 70) + ", " + (lx - 40) + " " + n(ly + 50) + ", " + (lx + 30) + " " + n(ly + 20) +
        " C" + (lx + 80) + " " + n(ly - 10) + ", " + (lx + 40) + " " + n(ly - 60) + ", " + lx + " " + n(ly - 30) +
        " C" + (lx - 40) + " " + n(ly) + ", " + (lx + 40) + " " + n(ly + 70) + ", " + (px - 30) + " " + (py + 2)) +
        '<g transform="rotate(8 ' + px + " " + py + ')">' +
        path("M" + (px - 22) + " " + (py - 4) + " L" + (px + 26) + " " + (py - 16) + " L" + (px - 4) + " " + (py + 18) + " L" + (px - 6) + " " + (py + 4) + " Z M" + (px - 6) + " " + (py + 4) + " L" + (px + 26) + " " + (py - 16), "ga-line ga-bg") + "</g>";
    } }
  };

  /* ---------- Measuring ---------- */
  // Positions from the layout (offsetTop), which the scroll-tied fades (transforms) don't move.
  function absTop(el) { var t = 0; while (el) { t += el.offsetTop; el = el.offsetParent; } return t; }
  function absLeft(el) { var t = 0; while (el) { t += el.offsetLeft; el = el.offsetParent; } return t; }
  function bottomOf(el) { return absTop(el) + el.offsetHeight; }
  // Where the section before a gap ends, and how wide the free space under it is.
  function before(sec) {
    var bottom = 0, width = sec.clientWidth, kids = sec.children;
    for (var i = 0; i < kids.length; i++) {
      var el = kids[i];
      if (!el.offsetHeight || getComputedStyle(el).position === "absolute") continue;
      if (el.matches(".walk") && wide.matches) {
        // The steps column: the last step's text. The screens are in the column beside it.
        var steps = el.querySelectorAll(".walk-step"), last = steps[steps.length - 1];
        var lastKid = last && last.lastElementChild;
        if (lastKid) bottom = Math.max(bottom, bottomOf(lastKid));
        if (last) width = last.offsetWidth + 40;
        continue;
      }
      bottom = Math.max(bottom, bottomOf(el));
    }
    return { bottom: bottom, width: width };
  }
  function svgEl(cls) {
    var s = document.createElementNS(NS, "svg");
    s.setAttribute("class", cls);
    s.setAttribute("aria-hidden", "true");
    s.setAttribute("focusable", "false");
    return s;
  }

  /* ---------- Drawing ---------- */
  var gapSvgs = {};
  function drawGaps() {
    for (var i = 1; i < order.length; i++) {
      var prev = document.getElementById(order[i - 1]), sec = document.getElementById(order[i]);
      var label = sec && sec.querySelector(".label"), a = art[order[i]];
      if (!prev || !label || !a) continue;
      var s = gapSvgs[order[i]];
      if (!s) { s = gapSvgs[order[i]] = svgEl("gap-art"); sec.appendChild(s); }
      var room = before(prev);
      var sq = 4.4, mid = label.offsetHeight / 2;                     // the square's centre, in the label
      var avail = absTop(label) + mid - (room.bottom + 26);          // from the section above to the square
      var inset = absLeft(label) - absLeft(sec);                       // the section's side padding
      var across = Math.min(room.width, sec.clientWidth - inset) - inset - 4;
      var k = Math.min(1, avail / a.h, across / a.w);
      if (!(k >= 0.5)) { s.innerHTML = ""; s.style.display = "none"; continue; }
      s.style.display = "";
      // The drawing sits in the section, not in the label, so it doesn't fade in with the
      // section's content. Placed at the label's square: where 0,0 puts it is the origin
      // it's positioned from (an SVG has no offsetParent to ask).
      s.style.left = "0px";
      s.style.top = "0px";
      var o = s.getBoundingClientRect(), r = sec.getBoundingClientRect();
      s.style.left = n(r.left - o.left + absLeft(label) - absLeft(sec) + sq) + "px";
      s.style.top = n(r.top - o.top + absTop(label) - absTop(sec) + mid) + "px";
      var top = -Math.min(avail / k, 360), bot = -(mid + 18) / k;
      s.innerHTML = '<g transform="scale(' + n(k * 100) / 100 + ')">' + a.draw(top, bot) + "</g>";
    }
  }

  var walk = document.querySelector("#workflow .walk"), stepSvg = null;
  function rect(el, box, sx) {
    var r = el.getBoundingClientRect();
    return { l: r.left - box.left + sx, r: r.right - box.left + sx, t: r.top - box.top, b: r.bottom - box.top };
  }
  function drawSteps() {
    if (!walk) return;
    if (!stepSvg) { stepSvg = svgEl("walk-thread"); walk.appendChild(stepSvg); }
    var steps = walk.querySelectorAll(".walk-step"), box = walk.getBoundingClientRect(), sx = walk.scrollLeft, h = "";
    if (wide.matches) {
      var room = Math.max(0, box.left - 8);
      for (var i = 0; i + 1 < steps.length; i++) {
        var badge = steps[i].querySelector(".walk-kicker span"), text = steps[i].lastElementChild;
        var next = steps[i + 1].querySelector(".walk-kicker span");
        if (!badge || !text || !next) continue;
        var a = rect(badge, box, 0), p = rect(text, box, 0), z = rect(next, box, 0);
        var x0 = a.l + 14, y0 = p.b + 18, x1 = z.l + 14, y1 = z.t - 10, d = y1 - y0;
        if (d < 60) continue;
        var w = i % 2 ? -Math.min(70, room + x0 - 6) : 70;
        h += dots("M" + n(x0) + " " + n(y0) + " C" + n(x0 + w) + " " + n(y0 + d * 0.3) + ", " + n(x1 - w * 1.6) + " " + n(y1 - d * 0.45) + ", " + n(x1) + " " + n(y1)) +
          arrow(x1, y1, Math.PI / 2);
      }
    } else if (phone.matches) {
      // Sideways, from the end of each step's name ("01 Import") to the next step's number.
      for (var j = 0; j + 1 < steps.length; j++) {
        var kick = steps[j].querySelector(".walk-kicker"), nb = steps[j + 1].querySelector(".walk-kicker span");
        if (!kick || !nb) continue;
        var range = document.createRange();
        range.selectNodeContents(kick);
        var tr = range.getBoundingClientRect();
        var xs = tr.right - box.left + sx + 12, ys = (tr.top + tr.bottom) / 2 - box.top;
        var e = rect(nb, box, sx), xe = e.l - 8, ye = (e.t + e.b) / 2, dx = xe - xs;
        if (dx < 50) continue;
        h += dots("M" + n(xs) + " " + n(ys) + " C" + n(xs + dx * 0.3) + " " + n(ys - 22) + ", " + n(xe - dx * 0.35) + " " + n(ye + 22) + ", " + n(xe) + " " + n(ye)) +
          arrow(xe, ye, 0);
      }
    }
    stepSvg.style.display = h ? "" : "none";
    stepSvg.innerHTML = h;
  }

  var raf = 0;
  function draw() { raf = 0; drawGaps(); drawSteps(); }
  function soon() { if (!raf) raf = requestAnimationFrame(draw); }
  draw();
  window.addEventListener("resize", soon);
  window.addEventListener("load", soon);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(soon);
  // FAQ answers opening, images arriving, the full-screen layout switching on: redraw.
  if ("ResizeObserver" in window) {
    var ro = new ResizeObserver(soon);
    // The sections' content too: a section centres its content, so content that grows
    // (the AI answer's quotes being checked) moves the label without resizing the section.
    Array.prototype.forEach.call(document.querySelectorAll("main > section, main > section > :not(svg)"), function (s) { ro.observe(s); });
    if (walk) ro.observe(walk);
  }
})();
