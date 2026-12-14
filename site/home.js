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
   - Scrolling is the browser's own, with nothing added: no snapping and nothing that
     moves after you stop. Between sections there is an empty stretch of page (--gap in
     style.css), so a section scrolls up and off, the empty grid passes, and the next
     section scrolls in. Where the browser supports scroll-driven animations, each
     section's content fades in and out tied to the scroll position (style.css).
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

})();
