// Launch counts and the conversion funnel (docs/analytics.md). Loaded only when release.toml has
// analytics = true, which also adds the <meta name="vaundro-counter"> addresses: the demo (launch
// counts) and the hosted app (the funnel on /ops). Sends one event name per action to each, with
// navigator.sendBeacon: no cookies, no storage, no IDs, no page text, no address of the page.
(function () {
  var urls = [].map.call(document.querySelectorAll('meta[name="vaundro-counter"]'), function (m) {
    return m.getAttribute("content");
  }).filter(Boolean);
  if (!urls.length || !navigator.sendBeacon) { return; }
  function count(name) {
    urls.forEach(function (url) {
      try { navigator.sendBeacon(url, new Blob([name], { type: "text/plain" })); } catch (e) { /* never block a click */ }
    });
  }
  // A visit: this page was opened from another site, a search, a bookmark or a typed address, not by
  // a link inside vaundro.com. Only the referrer's host is compared here; nothing about it is sent.
  var from = "";
  try { from = document.referrer ? new URL(document.referrer).hostname : ""; } catch (e) { from = ""; }
  if (from !== location.hostname) { count("site_visit"); }
  var path = location.pathname.replace(/index\.html$/, "");
  if (path === "/") { count("home_visit"); }

  document.addEventListener("click", function (event) {
    var a = event.target.closest && event.target.closest("a[href]");
    if (!a) { return; }
    var host;
    try { host = new URL(a.href).hostname; } catch (e) { return; }
    if (host === "demo.vaundro.com") { count("demo_cta"); return; }
    if (host === "app.vaundro.com") { count("trial_cta"); return; }
    if (host === "github.com") {
      var h = a.getAttribute("href");
      count(/#quick-start|\/docs\/installation/.test(h) ? "install_guide" : "github_click");
    }
  }, true);

  var form = document.getElementById("waitlist-form");
  if (form) {
    // Counts a form that passed the check (email and consent filled). The page checks the
    // fields itself (novalidate), so a submit with an empty field still fires this event.
    // Kit's own dashboard shows who confirmed; this only says how many sent it.
    form.addEventListener("submit", function () { if (form.checkValidity()) { count("waitlist_sent"); } });
  }
})();
