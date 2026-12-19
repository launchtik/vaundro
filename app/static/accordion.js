/* Boxes that share a name (<details name="...">) open one at a time, and slide: the open box closes while
   the picked one opens, both at once. Without this script the browser still keeps one open (current
   browsers do that for <details name>), just without the slide. Every other box grows open and shuts in
   place too, so the eye keeps its place; a click mid-slide turns it round from where it is. Menus that open
   over the page (their content is taken out of the flow) just open. With reduced motion asked for, no slide. */
(function () {
  "use strict";
  var MS = 260, EASE = "cubic-bezier(.2, .7, .2, 1)";
  var still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)");

  // Take the name off, so the browser doesn't snap the other box shut before it can slide.
  var groups = {};
  document.querySelectorAll("details[name]").forEach(function (d) {
    var g = d.getAttribute("name");
    d.removeAttribute("name");
    d.dataset.group = g;
    (groups[g] = groups[g] || []).push(d);
  });

  function stop(d) {
    var h = d.getBoundingClientRect().height;
    if (d._slide) { d._slide.onfinish = null; d._slide.cancel(); d._slide = null; }
    return h;
  }
  function slide(d, from, to, done) {
    d.style.overflow = "hidden";
    d.style.boxSizing = "border-box";
    var a = d._slide = d.animate([{ height: from + "px" }, { height: to + "px" }], { duration: MS, easing: EASE });
    a.onfinish = function () {
      d._slide = null;
      if (done) done();
      d.style.overflow = d.style.boxSizing = "";
    };
  }
  // Open or close one box. A box that is sliding shut counts as closed, so a click mid-slide turns it round.
  function setOpen(d, open) {
    if ((d.open && !d._closing) === open) return;
    var from = stop(d);
    d._closing = false;
    if ((still && still.matches) || !d.animate) { d.open = open; d.style.overflow = d.style.boxSizing = ""; return; }
    if (open) {
      d.open = true;
      slide(d, from, d.getBoundingClientRect().height);
    } else {
      d.open = false;
      var to = d.getBoundingClientRect().height;
      d.open = true;
      d._closing = true;
      slide(d, from, to, function () { d._closing = false; d.open = false; });
    }
  }

  Object.keys(groups).forEach(function (g) {
    groups[g].forEach(function (d) {
      var s = d.querySelector(":scope > summary");
      if (!s) return;
      s.addEventListener("click", function (e) {
        e.preventDefault();
        var opening = !d.open || d._closing;
        groups[g].forEach(function (o) { if (o !== d) setOpen(o, false); });
        setOpen(d, opening);
      });
    });
    // If more than one starts open, keep the first.
    var open = groups[g].filter(function (d) { return d.open; });
    open.slice(1).forEach(function (d) { d.open = false; });
  });

  // Every other box: grow in place. Clicks on links or buttons inside a summary keep doing their own thing.
  function overlays(d) {
    var c = d.querySelector(":scope > :not(summary)");
    return c && /^(absolute|fixed)$/.test(getComputedStyle(c).position);
  }
  document.addEventListener("click", function (e) {
    var s = e.target.closest && e.target.closest("summary");
    var d = s && s.parentElement;
    if (!d || d.tagName !== "DETAILS" || d.dataset.group || e.defaultPrevented) return;
    if (e.target.closest("a, button, input, select, textarea, label") && e.target !== s) return;
    if (overlays(d)) return;  // a menu over the page: the browser opens and shuts it
    e.preventDefault();
    setOpen(d, !d.open || d._closing);
  });
})();
