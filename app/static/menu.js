/* The Admin menu in the top bar is a <details>: it opens and closes without this script. This adds what a
   menu should do: Escape closes it and puts focus back on "Admin", and a click elsewhere closes it. */
(function () {
  "use strict";
  document.querySelectorAll("details.admin-menu").forEach(function (d) {
    var s = d.querySelector("summary");
    d.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && d.open) { d.open = false; s.focus(); }
    });
    document.addEventListener("click", function (e) { if (d.open && !d.contains(e.target)) d.open = false; });
    d.addEventListener("focusout", function (e) { if (d.open && e.relatedTarget && !d.contains(e.relatedTarget)) d.open = false; });
  });
})();
