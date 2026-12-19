/* The sidebar (base.html). Wide screens: the fold button folds it to a thin strip and opens it again (its icon flips in CSS); the
   choice is kept per browser. Below 1101px it is hidden and the Menu button slides it in over the page:
   the rest of the page can't be reached until it closes (Escape, ✕, a click beside it, or following a link),
   and focus goes back to Menu. */
(function () {
  "use strict";
  var side = document.getElementById("side");
  if (!side) return;
  var root = document.documentElement;
  var fold = side.querySelector(".side-fold");
  var close = side.querySelector(".side-close");
  var open = document.querySelector(".side-menu");
  var narrow = window.matchMedia("(max-width: 1100px)");
  var others = function () { return document.querySelectorAll("body > :not(#side):not(script):not(.side-shade)"); };

  // ---- colour mode: light unless this browser chose dark (side-head.js applies the choice on load) ----
  var modes = side.querySelectorAll("[data-mode-set]");
  function showMode() {
    var m = root.getAttribute("data-mode") === "light" ? "light" : "dark";
    modes.forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-mode-set") === m)); });
  }
  modes.forEach(function (b) {
    b.addEventListener("click", function () {
      var m = b.getAttribute("data-mode-set");
      if (m === "light") root.setAttribute("data-mode", "light"); else root.removeAttribute("data-mode");
      try { localStorage.setItem("vaundro:mode", m); } catch (e) { /* storage blocked: this page only */ }
      showMode();
    });
  });
  showMode();

  // ---- folding (wide screens) ----
  function setFolded(f) {
    root.classList.toggle("side-folded", f);
    fold.setAttribute("aria-expanded", String(!f));
    fold.title = f ? "Open the sidebar" : "Fold the sidebar";
    fold.querySelector(".visually-hidden").textContent = fold.title;
    try { localStorage.setItem("vaundro:side", f ? "folded" : "open"); } catch (e) { /* storage blocked */ }
  }
  setFolded(root.classList.contains("side-folded"));
  fold.addEventListener("click", function () {
    setFolded(!root.classList.contains("side-folded"));
    fold.focus();
  });

  // ---- slide-in (narrow screens) ----
  var shade = document.createElement("div");
  shade.className = "side-shade";
  side.after(shade);
  function setOpen(o, returnFocus) {
    root.classList.toggle("side-open", o);
    if (open) open.setAttribute("aria-expanded", String(o));
    others().forEach(function (el) { if (o) el.setAttribute("inert", ""); else el.removeAttribute("inert"); });
    if (o) {
      side.setAttribute("role", "dialog");
      side.setAttribute("aria-modal", "true");
      var cur = side.querySelector("[aria-current]") || close;
      cur.focus({ preventScroll: true });
      cur.scrollIntoView({ block: "nearest" });
    } else {
      side.removeAttribute("role");
      side.removeAttribute("aria-modal");
      if (returnFocus && open) open.focus();
    }
  }
  if (open) open.addEventListener("click", function () { setOpen(true); });
  close.addEventListener("click", function () { setOpen(false, true); });
  shade.addEventListener("click", function () { setOpen(false, true); });
  side.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && root.classList.contains("side-open")) { e.preventDefault(); setOpen(false, true); }
  });
  side.addEventListener("click", function (e) {  // a link to this same page (e.g. "+ New project") still closes it
    if (e.target.closest("a") && root.classList.contains("side-open")) setOpen(false);
  });
  narrow.addEventListener("change", function () { if (!narrow.matches && root.classList.contains("side-open")) setOpen(false); });

  // ---- "+ New project": open the form it points to ----
  function openTarget() {
    var d = location.hash && document.getElementById(location.hash.slice(1));
    if (!d || d.tagName !== "DETAILS") return;
    d.open = true;
    var f = d.querySelector("input, textarea");
    if (f) f.focus({ preventScroll: true });
    d.scrollIntoView({ block: "center" });
  }
  window.addEventListener("hashchange", openTarget);
  // On a fresh load the browser's own jump to the #address comes later and takes focus off the field, so wait for it.
  if (document.readyState === "complete") openTarget();
  else window.addEventListener("load", function () { setTimeout(openTarget, 0); });
})();
