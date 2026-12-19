// Runs in <head>, before the page is drawn: a sidebar the viewer folded stays folded on the next page, and a
// browser that chose dark mode gets it (no flash of the open sidebar or of light; base.html starts light). side.js does the rest.
// It also names the direction of the page slide (theme.css, "Moving between pages"): "back" for the browser's
// Back, a breadcrumb or Previous interview; "same" when the page reloads itself after a save or a delete, so
// only the cards that changed move. Both the page being left and the page arriving need it.
(function () {
  var root = document.documentElement;
  root.classList.add("js");
  try {
    if (localStorage.getItem("vaundro:side") === "folded") root.classList.add("side-folded");
    if (localStorage.getItem("vaundro:mode") === "dark") root.removeAttribute("data-mode");
  } catch (e) { /* storage blocked: light, sidebar open */ }
})();
(function () {
  if (!("onpagereveal" in window)) return;
  var BACK = "vaundro:back";
  function kind(act) {
    if (!act || !act.entry || !act.from) return null;
    var a = new URL(act.from.url || location.href), b = new URL(act.entry.url);
    if (a.pathname === b.pathname) return "same";
    if (act.navigationType === "traverse") return act.entry.index < act.from.index ? "back" : null;
    try { return sessionStorage.getItem(BACK) ? "back" : null; } catch (e) { return null; }
  }
  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest("a[href]");
    if (!a) return;
    try {
      if (a.closest(".crumbs, .t-near") && (a.rel !== "next")) sessionStorage.setItem(BACK, "1");
      else sessionStorage.removeItem(BACK);
    } catch (err) { /* storage blocked: every slide goes forward */ }
  }, true);
  window.addEventListener("pageswap", function (e) {
    var k = e.viewTransition && kind(e.activation);
    if (k) e.viewTransition.types.add(k);
  });
  window.addEventListener("pagereveal", function (e) {
    var k = e.viewTransition && kind(window.navigation && navigation.activation);
    if (k) e.viewTransition.types.add(k);
    try { sessionStorage.removeItem(BACK); } catch (err) { /* nothing kept */ }
  });
})();
