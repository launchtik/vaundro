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
  var dialog = null;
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
      document.body.appendChild(dialog);
    }
    var big = dialog.querySelector("img");
    big.src = src;
    big.alt = img.alt;
    dialog.showModal();
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-zoom]"), function (a) {
    a.setAttribute("aria-label", "Show this screenshot full size");
    a.addEventListener("click", function (e) {
      if (typeof HTMLDialogElement !== "function") return; // old browsers: follow the link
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
   - Mouse wheel, trackpad and keys move the page one section at a time. The wheel has to
     push past THRESHOLD pixels in one direction first (the page gives a little, --pull,
     and springs back if you stop), then the page eases slowly, speeds up and settles on
     the next section. While it glides, and until the wheel has been still for a moment
     (so a trackpad's momentum doesn't carry on), more wheel is ignored. Sections taller
     than the screen scroll as usual inside, and resist at their edges. If the page is left
     between sections (scrollbar, find in page), it settles on the nearest one. Touch
     screens keep their own scrolling, with the browser's snapping (style.css).
   - Each section gets .in while it covers the middle of the screen, and .fp-above once
     it has gone up past it, so its content swooshes in from below and out upwards.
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
  function measure() {
    root.style.setProperty("--topH", topH() + "px");
    if (walk) {
      var sec = walk.parentElement, s = sec.getBoundingClientRect(), w = walk.getBoundingClientRect();
      root.style.setProperty("--walk-head", Math.round(w.top - s.top) + "px");
      root.style.setProperty("--walk-tail", Math.round(s.bottom - w.bottom) + "px");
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
  var THRESHOLD = 320;          // pixels of wheel in one direction before the page moves
  var PULL = 26;                // how far the page gives while you push (px)
  var gliding = false, quiet = true, quietT = 0, acc = 0, accDir = 0, accT = 0, idleT = 0, pressed = false;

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
  // Slow at first, fast in the middle, then a quick settle.
  function ease(t) { return t < 0.5 ? 8 * t * t * t * t : 1 - Math.pow(-2 * t + 2, 4) / 2; }
  function glide(to) {
    var from = window.scrollY, dist = to - from;
    if (Math.abs(dist) < 2) return;
    var dur = Math.min(1250, Math.max(900, Math.abs(dist) * 0.9)), t0 = null;
    gliding = true; quiet = false; release();
    root.classList.add("gliding");
    function step(now) {
      if (t0 === null) t0 = now;
      var t = Math.min(1, (now - t0) / dur);
      window.scrollTo(0, from + dist * ease(t));
      if (t < 1) requestAnimationFrame(step);
      else { root.classList.remove("gliding"); gliding = false; waitQuiet(); }
    }
    requestAnimationFrame(step);
  }
  function waitQuiet() { clearTimeout(quietT); quietT = setTimeout(function () { quiet = true; }, 180); }
  function pull(px) {
    root.style.setProperty("--pull", px + "px");
    root.classList.toggle("pulling", px !== 0);
  }
  function release() { acc = 0; accDir = 0; clearTimeout(accT); pull(0); }
  function blocked(target) {
    if (document.querySelector("dialog[open]")) return true;
    for (var el = target; el && el !== document.body && el.nodeType === 1; el = el.parentElement) {
      var o = getComputedStyle(el).overflowY;
      if ((o === "auto" || o === "scroll") && el.scrollHeight > el.clientHeight + 1) return true;
    }
    return false;
  }
  function move(dir) {
    var list = stops(), y = window.scrollY, i = where(list, y);
    if (i < 0) { i = nearest(list, y); glide(dir > 0 ? list[i][0] : list[i][1]); return; }
    var j = i + dir;
    if (j >= 0 && j < list.length) glide(dir > 0 ? list[j][0] : list[j][1]);
  }

  window.addEventListener("wheel", function (e) {
    if (e.ctrlKey || e.defaultPrevented || Math.abs(e.deltaX) > Math.abs(e.deltaY) || blocked(e.target)) return;
    if (gliding || !quiet) { e.preventDefault(); waitQuiet(); return; }
    var dy = e.deltaY * (e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? window.innerHeight : 1);
    if (!dy) return;
    var dir = dy > 0 ? 1 : -1, list = stops(), y = window.scrollY, i = where(list, y);
    if (i >= 0 && list[i][1] > list[i][0]) {
      // Inside a tall section: scroll as usual, but stop at its edge.
      if (dir > 0 && y < list[i][1] - 1) {
        if (y + dy > list[i][1]) { e.preventDefault(); window.scrollTo({ top: list[i][1], behavior: "smooth" }); }
        release(); return;
      }
      if (dir < 0 && y > list[i][0] + 1) {
        if (y + dy < list[i][0]) { e.preventDefault(); window.scrollTo({ top: list[i][0], behavior: "smooth" }); }
        release(); return;
      }
    }
    e.preventDefault();
    if (i < 0) { move(dir); return; }
    if ((dir > 0 && i === list.length - 1) || (dir < 0 && i === 0)) { release(); return; }
    if (dir !== accDir) { release(); accDir = dir; }
    acc += Math.abs(dy);
    clearTimeout(accT);
    accT = setTimeout(release, 260);
    if (acc >= THRESHOLD) { move(dir); return; }
    pull(-dir * PULL * Math.min(1, acc / THRESHOLD));
  }, { passive: false });

  window.addEventListener("keydown", function (e) {
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || blocked(e.target)) return;
    if (e.target.closest && e.target.closest("input, textarea, select, button, summary, [contenteditable]")) return;
    var k = e.key, dir = 0;
    if (k === "PageDown" || (k === " " && !e.shiftKey) || k === "ArrowDown") dir = 1;
    else if (k === "PageUp" || (k === " " && e.shiftKey) || k === "ArrowUp") dir = -1;
    else if (k === "Home" || k === "End") {
      e.preventDefault(); var l = stops(); glide(k === "Home" ? 0 : l[l.length - 1][1]); return;
    } else return;
    if (gliding) { e.preventDefault(); return; }
    var list = stops(), y = window.scrollY, i = where(list, y);
    // Inside a tall section the keys scroll as usual until its edge.
    if (i >= 0 && list[i][1] > list[i][0] && ((dir > 0 && y < list[i][1] - 1) || (dir < 0 && y > list[i][0] + 1))) return;
    e.preventDefault();
    move(dir);
  });

  // Left between stops (scrollbar, find in page, a link): settle on the nearest.
  document.addEventListener("mousedown", function () { pressed = true; });
  document.addEventListener("mouseup", function () { pressed = false; settle(); });
  window.addEventListener("scroll", function () {
    clearTimeout(idleT);
    idleT = setTimeout(settle, 220);
  }, { passive: true });
  function settle() {
    if (gliding || pressed || root.classList.contains("snap-off")) return;
    if (window.matchMedia("(hover: none) and (pointer: coarse)").matches) return;
    var list = stops(), y = window.scrollY;
    if (where(list, y) >= 0) return;
    var i = nearest(list, y);
    glide(Math.abs(y - list[i][0]) < Math.abs(y - list[i][1]) ? list[i][0] : list[i][1]);
  }
})();
