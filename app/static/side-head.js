// Runs in <head>, before the page is drawn: a sidebar the viewer folded stays folded on the next page, and a
// browser that chose light mode gets it (no flash of the open sidebar or of dark). side.js does the rest.
(function () {
  var root = document.documentElement;
  root.classList.add("js");
  try {
    if (localStorage.getItem("vaundro:side") === "folded") root.classList.add("side-folded");
    if (localStorage.getItem("vaundro:mode") === "light") root.setAttribute("data-mode", "light");
  } catch (e) { /* storage blocked: dark, sidebar open */ }
})();
