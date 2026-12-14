/* "Show more" under a long list (highlights, transcripts): load the next page and add its items under the ones
   shown, instead of opening that page on its own. Focus moves to the first added item, and the count above the
   list says how many show now. Without this script the link opens the next page, which works the same way. */
(function () {
  "use strict";
  if (!window.fetch || !window.DOMParser) return;
  var busy = false;

  function say(count, shown) {
    var total = Number(count.getAttribute("data-total")), first = Number(count.getAttribute("data-first")) || 1;
    var noun = count.textContent.replace(/^.*\d\s+/, "");  // "highlights", "transcripts"
    var n = function (x) { return x.toLocaleString("en-US"); };
    count.textContent = "Showing " + (first > 1 ? n(first) + "–" + n(first + shown - 1) : n(shown)) + " of " + n(total) + " " + noun;
  }

  document.addEventListener("click", function (e) {
    var link = e.target.closest && e.target.closest("a[data-more]");
    if (!link || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var list = document.querySelector("[data-more-items]"), nav = link.closest("[data-more-nav]");
    if (!list || !nav) return;
    e.preventDefault();
    if (busy) return;
    busy = true;
    link.setAttribute("aria-busy", "true");
    link.textContent = "Loading…";
    fetch(link.href, { credentials: "same-origin", headers: { "Accept": "text/html" } })
      .then(function (r) {
        if (!r.ok || r.redirected) throw new Error("not loaded");
        return r.text();
      })
      .then(function (html) {
        var doc = new DOMParser().parseFromString(html, "text/html");
        var more = doc.querySelector("[data-more-items]");
        if (!more) throw new Error("not the list");  // signed out, or an error page
        var added = Array.prototype.map.call(more.children, function (el) { return document.importNode(el, true); });
        if (!added.length) throw new Error("nothing new");
        added.forEach(function (el) { list.appendChild(el); });
        // The next page's own link (or none, at the end). "Back to the first page" belongs to that page alone.
        var next = doc.querySelector("[data-more-nav] a[data-more]");
        if (next) {
          link.href = next.getAttribute("href");
          link.textContent = next.textContent;
          link.removeAttribute("aria-busy");
        } else {
          nav.remove();
        }
        var count = document.querySelector("[data-more-count]");
        if (count) say(count, list.children.length);
        var first = added[0], target = first.matches("tr") ? first.querySelector("a") : first;
        if (target === first) first.setAttribute("tabindex", "-1");
        if (target) target.focus();
      })
      .catch(function () {
        window.location.href = link.href;  // open the next page as it is
      })
      .then(function () { busy = false; });
  });
})();
