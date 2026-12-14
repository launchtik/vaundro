// Launch counts (docs/analytics.md). Loaded only when release.toml has analytics = true,
// which also adds <meta name="vaundro-counter">. Sends one event name per action to the demo
// server with navigator.sendBeacon: no cookies, no storage, no IDs, no page text.
(function () {
  var meta = document.querySelector('meta[name="vaundro-counter"]');
  var url = meta && meta.getAttribute("content");
  if (!url || !navigator.sendBeacon) { return; }
  function count(name) {
    try { navigator.sendBeacon(url, new Blob([name], { type: "text/plain" })); } catch (e) { /* never block a click */ }
  }
  var path = location.pathname.replace(/index\.html$/, "");
  if (path === "/") { count("home_visit"); }

  document.addEventListener("click", function (event) {
    var a = event.target.closest && event.target.closest("a[href]");
    if (!a) { return; }
    var host;
    try { host = new URL(a.href).hostname; } catch (e) { return; }
    if (host === "demo.vaundro.com") { count("demo_cta"); return; }
    if (host === "github.com") {
      var h = a.getAttribute("href");
      count(/#quick-start|\/docs\/installation/.test(h) ? "install_guide" : "github_click");
    }
  }, true);

  var form = document.getElementById("waitlist-form");
  if (form) {
    // Counts a form the browser accepted (email and consent filled). Kit's own dashboard
    // shows who confirmed; this only says how many sent it.
    form.addEventListener("submit", function () { count("waitlist_sent"); });
  }
})();
