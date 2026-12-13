/* The floating "Sheet N of 4" guide (_empty.html) can be closed. Closing it hides that step's sheet on
   this browser; the next step's sheet still shows. Without this script it simply stays open. */
(function () {
  "use strict";
  document.querySelectorAll(".empty.floating").forEach(function (sheet) {
    var key = "vaundro-guide-closed-" + (sheet.getAttribute("data-step") || "");
    try { if (localStorage.getItem(key)) { sheet.hidden = true; return; } } catch (e) { /* storage off: keep it open */ }
    var btn = sheet.querySelector(".sheet-close");
    if (!btn) return;
    btn.hidden = false;
    btn.addEventListener("click", function () {
      sheet.hidden = true;
      try { localStorage.setItem(key, "1"); } catch (e) { /* nothing to remember */ }
    });
  });
})();
