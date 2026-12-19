// Keeps the page still when a button sends a form, and shows notices next to what they are about.
//
// 1. Before a form is sent (POST), remember which button was pressed and where it was on screen.
// 2. When the server sends the browser back to the same page, scroll so that button is in the same spot,
//    give it focus again, and show the server's notice (?msg=) in a small box under it instead of at the
//    top of the page.
// 3. When a required field is empty or invalid, show the same small box under the field instead of the
//    browser's own bubble.
// Without JavaScript, or when a form leads to another page, everything behaves as before.
(function () {
  var KEY = "vaundro:place", root = document.documentElement;
  var actionOf = function (f) { return f.getAttribute("action") || location.pathname + location.search; };
  var formKey = function (f) {
    var a = actionOf(f), same = [].filter.call(document.forms, function (x) { return actionOf(x) === a; });
    return a + "|" + same.indexOf(f);
  };
  var buttons = function (f) { return f.querySelectorAll("button, input[type=submit], input[type=image]"); };

  // A small box under an element, in the same style as the page notices.
  var current = null, currentAnchor = null, keep = null;
  function close() { if (current) { current.remove(); current = null; currentAnchor = null; } }
  // Only for a box that floats: under the element, with a small notch pointing at it.
  function position() {
    if (!current || current.classList.contains("inline")) return;
    var r = currentAnchor.getBoundingClientRect(), vw = document.documentElement.clientWidth;
    current.style.maxWidth = Math.min(380, vw - 16) + "px";
    var left = Math.max(8, Math.min(r.left, vw - current.offsetWidth - 8));
    current.style.left = (left + window.scrollX) + "px";
    current.style.top = (r.bottom + window.scrollY + 10) + "px";
    current.style.setProperty("--arrow", Math.max(10, Math.min(r.left - left + Math.min(r.width / 2, 24) - 5, current.offsetWidth - 22)) + "px");
  }
  // Notices go in the page, right under what they are about, so they never cover anything: under the field,
  // or under the form (or the row the form sits in) of the pressed button. Only where that isn't possible
  // does the box float.
  function stacked(el) {
    var parent = el.parentElement;
    if (!parent || el === document.body) return false;
    var cs = getComputedStyle(parent), d = cs.display, own = getComputedStyle(el).display;
    return (d === "block" || d === "flow-root" || d === "list-item" || d === "table-cell" || d === "grid" ||
            (d === "flex" && cs.flexDirection.indexOf("column") === 0)) && own.indexOf("inline") !== 0;
  }
  function slot(anchor, kind) {
    var el = kind === "invalid" ? anchor : (anchor.form || anchor.closest("form") || anchor);
    for (var i = 0; el && i < 4; i++, el = el.parentElement) {
      if (stacked(el)) return el;
      if (el.matches("main, article, section, td, li")) break;
    }
    return null;
  }
  function pop(anchor, text, kind) {
    close();
    var box = document.createElement("div"), after = slot(anchor, kind);
    box.className = "notice-pop" + (kind ? " " + kind : "") + (after ? " inline" : "");
    box.setAttribute("role", kind === "invalid" ? "alert" : "status");
    box.textContent = "\u00a0";
    if (after) after.insertAdjacentElement("afterend", box); else document.body.appendChild(box);
    current = box; currentAnchor = anchor;
    position();
    // Filled a moment later so screen readers announce it.
    requestAnimationFrame(function () { if (current === box) { box.textContent = text; position(); if (keep) keep(); } });
  }
  // A floating box goes away on the next click or key; one in the page stays (removing it would move the page),
  // except a field's message, which goes once the field is changed.
  var floating = function () { return current && !current.classList.contains("inline"); };
  document.addEventListener("pointerdown", function (e) { if (floating() && !current.contains(e.target)) close(); }, true);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && floating()) close(); });
  window.addEventListener("resize", position);
  document.addEventListener("input", function (e) { if (floating() || (current && current.classList.contains("invalid") && e.target === currentAnchor)) close(); });

  // A box (<details>) that holds what a notice is about, or that the address points at (#summary, #ai), is
  // open, so the notice and the result can be seen. Boxes are closed again after every page load otherwise.
  function reveal(el) {
    for (var d = el && el.closest("details:not([open])"); d; d = d.parentElement && d.parentElement.closest("details:not([open])")) d.open = true;
  }
  function revealHash(hash) {
    var id = (hash || "").slice(1), target = null;
    try { target = id && document.getElementById(decodeURIComponent(id)); } catch (e) { /* bad escape in the address */ }
    if (target) reveal(target);
  }
  revealHash(location.hash || root.getAttribute("data-place-hash"));
  window.addEventListener("hashchange", function () { revealHash(location.hash); });

  // 2. Back on the same page after sending a form.
  var r = null;
  try { r = JSON.parse(sessionStorage.getItem(KEY) || "null"); sessionStorage.removeItem(KEY); } catch (e) { /* ignore */ }
  if (r && root.classList.contains("placing")) {
    var form = [].find.call(document.forms, function (f) { return formKey(f) === r.key; });
    var anchor = form && (buttons(form)[r.button] || form);
    // Inside a closed <details>, a button still has boxes in Chromium, so ask the browser whether it is drawn.
    var visible = function () {
      return anchor && anchor.isConnected && (anchor.checkVisibility ? anchor.checkVisibility() : anchor.getClientRects().length > 0);
    };
    var moved = false;
    var place = function () {
      if (moved) return;
      if (visible()) window.scrollTo(0, window.scrollY + anchor.getBoundingClientRect().top - r.top);
      else window.scrollTo(0, r.y);
      position();
      keep();
    };
    // A notice under a button near the bottom of the screen (or of a side panel that scrolls on its own):
    // scroll just enough to read it.
    keep = function () {
      if (!moved && current && current.getBoundingClientRect().bottom > window.innerHeight - 12) current.scrollIntoView({ block: "nearest" });
    };
    // The server's notice goes under the button. If the button is gone (say, the thing was deleted), the notice
    // stays where it is at the top of the page.
    var flash = document.querySelector("p.flash[data-msg]");
    if (flash && anchor) reveal(anchor);
    // A notice with an Undo button stays at the top, button and all.
    if (flash && visible() && !flash.querySelector(".undo")) { flash.remove(); pop(anchor, flash.textContent.trim()); }
    place();
    ["wheel", "touchmove", "keydown"].forEach(function (t) { window.addEventListener(t, function () { moved = true; }, { once: true, passive: true }); });
    document.addEventListener("DOMContentLoaded", place);  // after the page's other scripts have laid it out
    window.addEventListener("load", place);  // and again once fonts and pictures have settled
    if (visible() && anchor.focus) anchor.focus({ preventScroll: true });
    root.classList.remove("placing");
  }

  // 1. Remember where the pressed button is.
  document.addEventListener("submit", function (e) {
    var f = e.target;
    if ((f.getAttribute("method") || "get").toLowerCase() !== "post" || f.target) return;
    var b = e.submitter && f.contains(e.submitter) ? e.submitter : null, el = b || f;
    try {
      sessionStorage.setItem(KEY, JSON.stringify({
        t: Date.now(), path: location.pathname, y: window.scrollY, key: formKey(f),
        button: b ? [].indexOf.call(buttons(f), b) : -1, top: el.getBoundingClientRect().top,
      }));
    } catch (err) { /* ignore */ }
  });

  // 3. Our own box for an empty or invalid field, only for the first such field of a form.
  var shown = false;
  document.addEventListener("invalid", function (e) {
    var field = e.target;
    e.preventDefault();
    if (shown) return;
    shown = true;
    setTimeout(function () { shown = false; }, 0);
    field.setAttribute("aria-invalid", "true");
    field.addEventListener("input", function () { field.removeAttribute("aria-invalid"); }, { once: true });
    field.focus({ preventScroll: true });
    var rect = field.getBoundingClientRect();
    if (rect.top < 60 || rect.bottom > window.innerHeight - 90) field.scrollIntoView({ block: "center" });
    // Our own words for an empty field; the browser's for the rest (a wrong email and so on), in the reader's language.
    pop(field, field.validity.valueMissing ? (field.type === "checkbox" ? "Tick this box to go on." : "Fill in this field first.") : field.validationMessage, "invalid");
  }, true);
})();
