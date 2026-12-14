// Runs in <head>, before the page is drawn. After a form on this page was sent and the server sent the
// browser back to the same page, keep the viewer where they were: drop the #anchor the server added (it
// would jump the page) and let place.js put the pressed button back where it was on screen. One anchor is
// followed: a new AI answer (#answer-…), which the page should show rather than keep the question box in view.
(function () {
  try {
    var r = JSON.parse(sessionStorage.getItem("vaundro:place") || "null");
    if (!r || Date.now() - r.t > 30000 || r.path !== location.pathname) return;
    if (location.hash.indexOf("#answer-") === 0) return;
    var root = document.documentElement;
    root.classList.add("placing");
    if (location.hash) {
      root.setAttribute("data-place-hash", location.hash);
      history.replaceState(history.state, "", location.pathname + location.search);
    }
    if ("scrollRestoration" in history) history.scrollRestoration = "manual";
  } catch (e) { /* storage blocked: the page behaves as before */ }
})();
