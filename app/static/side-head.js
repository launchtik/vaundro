// Runs in <head>, before the page is drawn: a sidebar the viewer folded stays folded on the next page
// (no flash of the open sidebar). side.js does the rest.
(function () {
  var root = document.documentElement;
  root.classList.add("js");
  try { if (localStorage.getItem("vaundro:side") === "folded") root.classList.add("side-folded"); } catch (e) { /* storage blocked */ }
})();
