/* Home page only. Without JavaScript everything still shows: the screens sit one under
   another, every quote is marked as found, and each screen links to its full-size image.
   - [data-walk]: on a wide screen, the screen beside the steps changes as each step
     scrolls past (CSS keeps it in place; this marks the step and screen in view with .on)
   - [data-cites]: the answer's quotes are checked one by one when it comes into view,
     and pointing at a numbered citation lights up its quote
   - [data-path]: the little packets on the privacy diagram move while it's in view
   - [data-chat]: the MCP conversation plays once when it comes into view
   - [data-zoom]: opens a screenshot full size in a dialog (the dark one in dark mode)
   - .plan-pick: on phones, shows one plan's column of the comparison table at a time */
(function () {
  "use strict";
  var still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var IO = "IntersectionObserver" in window;
  function once(el, margin, fn) {
    if (!IO) { fn(); return; }
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { if (e.isIntersecting) { io.disconnect(); fn(); } });
    }, { rootMargin: margin });
    io.observe(el);
  }

  /* ---------- Steps and screens ---------- */
  var walk = document.querySelector("[data-walk]");
  if (walk) {
    var steps = Array.prototype.slice.call(walk.querySelectorAll(".walk-step"));
    var screens = Array.prototype.slice.call(walk.querySelectorAll(".walk-screen"));
    function show(n) {
      if (walk.classList.contains("tied")) return; // the scroll sets them (below)
      steps.forEach(function (s) { s.classList.toggle("on", s.getAttribute("data-step") === n); });
      screens.forEach(function (s) { s.classList.toggle("on", s.getAttribute("data-screen") === n); });
    }
    show("1");
    if (IO) {
      // a step counts as "in view" while it crosses the middle of the window
      var io = new IntersectionObserver(function (entries) {
        entries.forEach(function (e) { if (e.isIntersecting) show(e.target.getAttribute("data-step")); });
      }, { rootMargin: "-45% 0px -50% 0px" });
      steps.forEach(function (s) { io.observe(s); });
    }
    // Full-screen layout on a wide screen: the screens cross-fade as you scroll from one step
    // to the next (and the steps' text with them), with no movement of their own, so a
    // screen stays still while the page settles. The fade is short and sits a little past
    // halfway (FADE_FROM to FADE_TO of the way), so each screen holds for most of its step.
    var wideW = window.matchMedia("(min-width: 961px)"), bar = document.querySelector(".top");
    function pageY(el) { var t = 0; while (el) { t += el.offsetTop; el = el.offsetParent; } return t; }
    var FADE_FROM = 0.35, FADE_TO = 0.6;
    function fade(t) {
      t = Math.min(1, Math.max(0, (t - FADE_FROM) / (FADE_TO - FADE_FROM)));
      return t * t * (3 - 2 * t);
    }
    var tieRaf = 0;
    function tie() {
      tieRaf = 0;
      var on = !still && wideW.matches && document.documentElement.classList.contains("fp");
      walk.classList.toggle("tied", on);
      if (!on) {
        screens.concat(steps).forEach(function (el) { el.style.opacity = ""; });
        return;
      }
      var th = bar ? bar.offsetHeight : 0, y = window.scrollY;
      // The scroll position where each step sits in place.
      var at = steps.map(function (st, k) { return k === 0 ? pageY(walk.parentElement) - th : pageY(st) - th; });
      // Between two steps, each screen holds still for the first FADE_FROM of the way, the
      // two cross-fade quickly until FADE_TO, and the new screen holds for the rest, so it's
      // fully there well before its step reaches its place.
      var w = at.map(function (p, k) {
        if (y <= p) return k === 0 ? 1 : fade((y - at[k - 1]) / (p - at[k - 1]));
        return k === at.length - 1 ? 1 : 1 - fade((y - p) / (at[k + 1] - p));
      });
      screens.forEach(function (sc, k) {
        sc.style.opacity = w[k].toFixed(3);
        sc.classList.toggle("on", w[k] > 0.5);
      });
      steps.forEach(function (st, k) {
        st.style.opacity = (0.32 + 0.68 * w[k]).toFixed(3);
        st.classList.toggle("on", w[k] > 0.5);
      });
    }
    function tieSoon() { if (!tieRaf) tieRaf = requestAnimationFrame(tie); }
    // A screen that isn't showing, or a dimmed step's button, can still get keyboard focus
    // (Tab): bring that step into place first, so what has focus is what's in view.
    screens.concat(steps).forEach(function (el) {
      var k = Number(el.getAttribute("data-screen") || el.getAttribute("data-step")) - 1;
      el.addEventListener("focusin", function () {
        if (!wideW.matches || el.classList.contains("on")) return;
        var th = bar ? bar.offsetHeight : 0;
        var y = k === 0 ? pageY(walk.parentElement) - th : pageY(steps[k]) - th;
        // after the browser's own scroll to the focused link
        requestAnimationFrame(function () {
          window.scrollTo({ top: y, behavior: "instant" });
          if (walk.classList.contains("tied")) tie();
          else show(String(k + 1));
        });
      });
    });
    window.addEventListener("scroll", tieSoon, { passive: true });
    window.addEventListener("resize", tieSoon);
    window.addEventListener("load", tieSoon);
    tieSoon();
  }

  /* ---------- An answer's quotes ---------- */
  var sheet = document.querySelector("[data-cites]");
  if (sheet) {
    var items = Array.prototype.slice.call(sheet.querySelectorAll(".answer-cites li"));
    var cites = Array.prototype.slice.call(sheet.querySelectorAll(".cite"));
    function light(id, on) {
      cites.forEach(function (c) { c.classList.toggle("lit", on && c.getAttribute("href") === "#" + id); });
      items.forEach(function (li) { li.classList.toggle("lit", on && li.id === id); });
    }
    cites.forEach(function (c) {
      var id = c.getAttribute("href").slice(1);
      c.addEventListener("mouseenter", function () { light(id, true); });
      c.addEventListener("mouseleave", function () { light(id, false); });
      c.addEventListener("focus", function () { light(id, true); });
      c.addEventListener("blur", function () { light(id, false); });
      c.addEventListener("click", function (e) { e.preventDefault(); light(id, true); });
    });
    items.forEach(function (li) {
      li.addEventListener("mouseenter", function () { light(li.id, true); });
      li.addEventListener("mouseleave", function () { light(li.id, false); });
    });
    if (!still) {
      sheet.classList.add("checking");
      once(sheet, "0px 0px -30% 0px", function () {
        items.forEach(function (li, i) {
          setTimeout(function () { li.classList.add("checked"); light(li.id, true); }, 500 + i * 650);
        });
        setTimeout(function () { light("", false); }, 500 + items.length * 650);
      });
    }
  }

  /* ---------- Privacy path ---------- */
  var path = document.querySelector("[data-path]");
  if (path && !still) {
    if (IO) {
      new IntersectionObserver(function (entries) {
        entries.forEach(function (e) { path.classList.toggle("in", e.isIntersecting); });
      }).observe(path);
    } else path.classList.add("in");
  }

  /* ---------- MCP conversation ---------- */
  var chat = document.querySelector("[data-chat]");
  if (chat && !still && IO) {
    chat.classList.add("wait");
    once(chat, "0px 0px -25% 0px", function () { chat.classList.add("play"); chat.classList.remove("wait"); });
  }

  /* ---------- Full-size screenshots ---------- */
  var dialog = null, opener = null;
  var small = window.matchMedia("(max-width: 640px), (pointer: coarse) and (max-height: 500px)");
  function zoom(link) {
    var img = link.querySelector("img");
    var src = img.currentSrc || img.src;
    // the phone versions are already full size; otherwise open the 2x file of the same scheme
    if (!/-phone/.test(src)) src = src.replace(/(@2x)?\.webp(\?.*)?$/, "@2x.webp");
    if (!dialog) {
      dialog = document.createElement("dialog");
      dialog.className = "zoom";
      dialog.innerHTML = '<form method="dialog"><button class="btn zoom-close">Close</button></form><img alt="">';
      dialog.addEventListener("click", function (e) { if (e.target === dialog || e.target.tagName === "IMG") dialog.close(); });
      // Close, Escape or a tap outside: let the page scroll again and go back to the screenshot
      dialog.addEventListener("close", function () {
        document.documentElement.classList.remove("zoom-open");
        if (opener) { opener.focus({ preventScroll: true }); opener = null; }
      });
      document.body.appendChild(dialog);
    }
    var big = dialog.querySelector("img");
    big.src = src;
    big.alt = img.alt;
    opener = link;
    document.documentElement.classList.add("zoom-open");
    dialog.showModal();
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-zoom]"), function (a) {
    a.setAttribute("aria-label", "Show this screenshot full size");
    a.addEventListener("click", function (e) {
      if (typeof HTMLDialogElement !== "function") return; // old browsers: follow the link
      // phones: the link opens the image itself, where pinch zoom works; a dialog would be no bigger than the screen
      if (small.matches) return;
      e.preventDefault();
      zoom(a);
    });
  });

  /* ---------- One plan at a time in the table, on phones ---------- */
  var pick = document.querySelector(".plan-pick");
  var table = document.querySelector(".compare");
  if (pick && table) {
    var buttons = Array.prototype.slice.call(pick.querySelectorAll("button"));
    function showCol(col) {
      table.setAttribute("data-col", col);
      buttons.forEach(function (b) { b.setAttribute("aria-pressed", b.getAttribute("data-col") === col ? "true" : "false"); });
    }
    buttons.forEach(function (b) { b.addEventListener("click", function () { showCol(b.getAttribute("data-col")); }); });
    pick.hidden = false;
    document.documentElement.classList.add("js-plan-pick");
    showCol("3");
  }
})();

/* Full-screen sections and the side bar (style.css, "Full-screen sections").
   - With "reduce motion" off, <html> gets .fp: each section fills the screen.
   - Going down, the page stops at every section (see "One section at a time" below);
     going up it scrolls freely. Touch screens use the browser's snapping going down.
   - Where the browser supports scroll-driven animations, each section's content fades in
     and out tied to the scroll position (style.css).
   - Each section gets .in while it covers the middle of the screen, which also marks it in
     the side bar.
   - --topH and, on wide screens, --walk-head / --walk-tail are measured so the How it
     works steps (each a stop of its own there) line up with the screen.
   - The side bar ([data-rail]) slides in once the hero has gone and marks the section in
     view with aria-current, and the ones already passed with .done. With "reduce motion"
     on it still shows, and the page scrolls normally. */
(function () {
  "use strict";
  var root = document.documentElement;
  var still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var wideQ = window.matchMedia("(min-width: 961px)");
  var sections = Array.prototype.slice.call(document.querySelectorAll("main > section"));
  var rail = document.querySelector("[data-rail]");
  var links = rail ? Array.prototype.slice.call(rail.querySelectorAll("a")) : [];
  var top = document.querySelector(".top");
  var walk = document.querySelector("#workflow .walk");
  if (!sections.length || !("IntersectionObserver" in window)) return;

  function topH() { return top ? top.offsetHeight : 0; }
  function pageTop(el) { var t = 0; while (el) { t += el.offsetTop; el = el.offsetParent; } return t; }
  function measure() {
    root.style.setProperty("--topH", topH() + "px");
    if (walk) {
      // Layout positions, not on-screen ones: the fade-in moves the steps a little while
      // it runs, and that must not change where they stop.
      var sec = walk.parentElement, st = pageTop(sec), wt = pageTop(walk);
      root.style.setProperty("--walk-head", Math.round(wt - st) + "px");
      root.style.setProperty("--walk-tail", Math.round(st + sec.offsetHeight - wt - walk.offsetHeight) + "px");
    }
  }
  measure();
  window.addEventListener("resize", measure);
  window.addEventListener("load", measure);
  if (!still) {
    root.classList.add("fp");
    measure();
    sections[0].classList.add("in");
  }

  function mark(id) {
    var past = true;
    links.forEach(function (a) {
      var here = a.getAttribute("href") === "#" + id;
      if (here) { a.setAttribute("aria-current", "true"); past = false; }
      else a.removeAttribute("aria-current");
      a.classList.toggle("done", past && !here && id !== "");
    });
    if (rail) rail.classList.toggle("show", id !== "");
  }
  var io = new IntersectionObserver(function (entries) {
    entries.forEach(function (e) {
      var sec = e.target;
      sec.classList.toggle("in", e.isIntersecting);
      sec.classList.toggle("fp-above", !e.isIntersecting && e.boundingClientRect.top < 0);
      if (e.isIntersecting) mark(sec.classList.contains("hero") ? "" : sec.id);
    });
  }, { rootMargin: "-40% 0px -40% 0px" });
  sections.forEach(function (s) { io.observe(s); });

  if (still) return;

  /* ---------- One section at a time ---------- */
  // Going down, with a mouse or trackpad the page follows the wheel (a light catch-up
  // smooths a mouse wheel's notches) but each scroll goes at most to the next section's
  // place and stops there. Going up is plain scrolling, with no stops or snapping. The rest of that swipe (a trackpad's momentum, or more notches without
  // a pause) is ignored, so the page lands once and stays still. A new swipe, the wheel
  // turned the other way, or a short pause lets the next scroll go on to the section after.
  // If a scroll down stops part way close to a section's place (within a fifth of the
  // screen), the page eases there; further away it stays where it stopped, and the next
  // scroll down still stops at the next section.
  // Touch screens use the browser's own snapping (style.css), only while going down and
  // only near a section's place; a flick down that would carry past the next section is
  // held there (see "Touch" below).
  var coarse = window.matchMedia("(hover: none) and (pointer: coarse)");
  var QUIET = 200;   // ms without wheel that ends a swipe
  var NEAR = 0.2;    // eases to a section only from this share of the screen's height away
  var tgt = null, pos = 0, raf = 0, gest = null, quietT = 0, idleT = 0, pressed = false;
  var lastDir = 1, lastY = window.scrollY;
  var gliding = false, glideId = 0;

  // Stops: [start, end] scroll positions. Equal for a section that fits the screen; a
  // range for one taller than the screen, which scrolls freely between the two.
  // Page positions from offsetTop, which the little give while pushing (a transform) doesn't move.
  function absTop(el) { var t = 0; while (el) { t += el.offsetTop; el = el.offsetParent; } return t; }
  function stops() {
    var vh = window.innerHeight, th = topH();
    var max = Math.max(0, document.documentElement.scrollHeight - vh), list = [];
    function add(a, b) {
      a = Math.max(0, Math.min(max, Math.round(a))); b = Math.max(a, Math.min(max, Math.round(b)));
      if (b - a < 48) b = a; // a few pixels too tall: treat it as fitting
      list.push([a, b]);
    }
    sections.forEach(function (sec, i) {
      var t = absTop(sec), start = t - (i === 0 ? 0 : th), end = t + sec.offsetHeight - vh;
      if (i === 0) start = 0;
      if (sec.id === "workflow" && walk && wideQ.matches) {
        var steps = walk.querySelectorAll(".walk-step");
        add(start, start);
        for (var k = 1; k < steps.length; k++) {
          var s = absTop(steps[k]) - th;
          add(s, k === steps.length - 1 ? end : s);
        }
        return;
      }
      add(start, Math.max(start, end));
    });
    list[list.length - 1][1] = max; // the last section runs on to the footer
    return list.filter(function (s, i) { return i === 0 || s[0] > list[i - 1][1] + 1; });
  }
  function where(list, y) {
    for (var i = 0; i < list.length; i++) if (y >= list[i][0] - 2 && y <= list[i][1] + 2) return i;
    return -1;
  }
  function nearest(list, y) {
    var best = 0, d = Infinity;
    list.forEach(function (s, i) {
      var t = Math.min(Math.abs(y - s[0]), Math.abs(y - s[1]));
      if (t < d) { d = t; best = i; }
    });
    return best;
  }
  // The section places just past y in each direction: down to the next start, up to the
  // previous end. Inside a tall section these are the neighbours' places, so it scrolls
  // freely inside and still stops at the next section.
  function limits(list, y) {
    var lo = 0, hi = list[list.length - 1][1];
    for (var i = 0; i < list.length; i++) {
      if (list[i][0] > y + 1) { hi = list[i][0]; break; }
    }
    for (var j = list.length - 1; j >= 0; j--) {
      if (list[j][1] < y - 1) { lo = list[j][1]; break; }
    }
    return [lo, hi];
  }
  function follow() {
    raf = 0;
    if (tgt === null) return;
    pos += (tgt - pos) * 0.5;
    if (Math.abs(tgt - pos) < 0.6) pos = tgt;
    jump(Math.round(pos));
    if (pos !== tgt) raf = requestAnimationFrame(follow);
    else tgt = null;
  }
  // Straight to y, whatever the page's CSS scroll-behavior says.
  function jump(y) { window.scrollTo({ top: y, behavior: "instant" }); }
  function kick() { if (!raf) raf = requestAnimationFrame(follow); }

  function blocked(target) {
    if (document.querySelector("dialog[open]")) return true;
    for (var el = target; el && el !== document.body && el.nodeType === 1; el = el.parentElement) {
      var o = getComputedStyle(el).overflowY;
      if ((o === "auto" || o === "scroll") && el.scrollHeight > el.clientHeight + 1) return true;
    }
    return false;
  }

  window.addEventListener("wheel", function (e) {
    if (coarse.matches || e.ctrlKey || e.defaultPrevented || Math.abs(e.deltaX) > Math.abs(e.deltaY) || blocked(e.target)) return;
    var dy = e.deltaY * (e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? window.innerHeight : 1);
    if (!dy) return;
    stopGlide();
    if (dy < 0) {
      // Going up is plain scrolling: no stops and no snapping.
      lastDir = -1;
      if (tgt !== null) { tgt = null; if (raf) { cancelAnimationFrame(raf); raf = 0; } }
      gest = null; clearTimeout(quietT);
      return;
    }
    e.preventDefault();
    lastDir = 1;
    var dir = 1, a = Math.abs(dy);
    if (gest && gest.dir === dir && gest.landed) {
      // Still the swipe that just landed: its momentum only fades, so ignore it, unless the
      // wheel clearly picks up again (a new swipe): rising, and well above the lowest push
      // since landing.
      gest.low = Math.min(gest.low, a);
      var up = a > gest.last && a > gest.low * 2 + 6;
      gest.last = a;
      if (!up) { waitQuiet(); return; }
      gest = null;
    }
    if (!gest || gest.dir !== dir) {
      var y = tgt === null ? window.scrollY : tgt;
      if (tgt === null) pos = window.scrollY;
      var l = limits(stops(), y);
      gest = { dir: dir, lo: l[0], hi: l[1], landed: false, last: a, low: Infinity };
    }
    gest.last = a;
    var base = tgt === null ? window.scrollY : tgt;
    if (tgt === null) pos = window.scrollY;
    var next = base + dy;
    if (next >= gest.hi) { next = gest.hi; gest.landed = dir > 0; }
    if (next <= gest.lo) { next = gest.lo; gest.landed = dir < 0; }
    tgt = next;
    kick();
    waitQuiet();
  }, { passive: false });
  function waitQuiet() { clearTimeout(quietT); quietT = setTimeout(function () { gest = null; settle(); }, QUIET); }

  // Slow at first, fast in the middle, then a quick settle (keys).
  function ease(t) { return t < 0.5 ? 8 * t * t * t * t : 1 - Math.pow(-2 * t + 2, 4) / 2; }
  function outCubic(t) { return 1 - Math.pow(1 - t, 3); }
  function aimAt(i, end) { return function () { var l = stops(); return l[Math.min(i, l.length - 1)][end]; }; }
  // The page moves to a place by itself; any wheel, touch or click stops it at once.
  function glide(to, dur, fn, aim) {
    var from = window.scrollY, dist = to - from;
    if (Math.abs(dist) < 2) { jump(to); return; }
    dur = dur || Math.min(1000, Math.max(700, Math.abs(dist) * 0.8)); fn = fn || ease;
    var id = ++glideId, t0 = null;
    gliding = true;
    function step(now) {
      if (id !== glideId) return;
      if (t0 === null) t0 = now;
      var t = Math.min(1, (now - t0) / dur);
      if (aim) dist = aim() - from;
      jump(from + dist * fn(t));
      if (t < 1) requestAnimationFrame(step); else gliding = false;
    }
    requestAnimationFrame(step);
  }
  function stopGlide() { if (gliding) { glideId++; gliding = false; } }

  // Left part way between two sections (a scroll that stopped short, the scrollbar, find
  // in page) close to a section's place: ease there. Further away, stay put.
  function settle() {
    if (gliding || gest || tgt !== null || pressed || lastDir < 0 || coarse.matches || root.classList.contains("snap-off")) return;
    var list = stops(), y = window.scrollY;
    if (where(list, y) >= 0) return;
    var i = nearest(list, y), end = Math.abs(y - list[i][0]) < Math.abs(y - list[i][1]) ? 0 : 1;
    if (Math.abs(list[i][end] - y) > window.innerHeight * NEAR) return;
    glide(list[i][end], 260 + Math.abs(list[i][end] - y) * 0.9, outCubic, aimAt(i, end));
  }
  window.addEventListener("scroll", function () {
    var y = window.scrollY;
    if (!gliding && tgt === null && Math.abs(y - lastY) > 2) lastDir = y > lastY ? 1 : -1;
    lastY = y;
    // Touch screens: the browser's snapping only while going down.
    if (coarse.matches) root.classList.toggle("going-up", lastDir < 0);
    clearTimeout(idleT);
    idleT = setTimeout(settle, 220);
  }, { passive: true });
  // Touch: the browser snaps only near a section's place (proximity, style.css), and its
  // scroll-snap-stop isn't kept by every browser with that, so a flick down is held here
  // at the next section's place: once the page passes it, it goes back to it and stays
  // until the flick has run out. A new touch going down can then go on to the next one.
  var touchHi = null, touchT = 0;
  window.addEventListener("touchstart", function (e) {
    if (!coarse.matches || e.touches.length > 1 || blocked(e.target)) { touchHi = null; return; }
    var y = window.scrollY;
    touchHi = limits(stops(), y)[1];
    if (touchHi <= y + 1) touchHi = null;
  }, { passive: true });
  window.addEventListener("scroll", function () {
    if (touchHi === null || !coarse.matches) return;
    clearTimeout(touchT);
    touchT = setTimeout(function () { touchHi = null; }, 400);
    if (lastDir > 0 && window.scrollY > touchHi + 2) { lastY = touchHi; jump(touchHi); }
  }, { passive: true });
  // A tap on a link (the side bar, "See pricing") scrolls by itself: don't hold that.
  document.addEventListener("click", function () { touchHi = null; }, true);
  document.addEventListener("mousedown", function () { pressed = true; stopGlide(); });
  document.addEventListener("mouseup", function () { pressed = false; clearTimeout(idleT); idleT = setTimeout(settle, 220); });

  // Page Up/Down, Space and the arrow keys go one section; inside a tall section they
  // scroll as usual until its edge.
  window.addEventListener("keydown", function (e) {
    if (coarse.matches || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || blocked(e.target)) return;
    if (e.target.closest && e.target.closest("input, textarea, select, button, summary, [contenteditable]")) return;
    var k = e.key, dir = 0;
    if (k === "PageDown" || (k === " " && !e.shiftKey) || k === "ArrowDown") dir = 1;
    else if (k === "PageUp" || (k === " " && e.shiftKey) || k === "ArrowUp") { lastDir = -1; return; } // up: as usual
    else return;
    var list = stops(), y = window.scrollY, i = where(list, y);
    if (i >= 0 && list[i][1] > list[i][0] && ((dir > 0 && y < list[i][1] - 1) || (dir < 0 && y > list[i][0] + 1))) return;
    e.preventDefault();
    if (gliding) return;
    var l = limits(list, y), to = dir > 0 ? l[1] : l[0];
    for (var j = 0; j < list.length; j++) if (list[j][dir > 0 ? 0 : 1] === to) break;
    glide(to, 0, 0, j < list.length ? aimAt(j, dir > 0 ? 0 : 1) : null);
  });
})();
