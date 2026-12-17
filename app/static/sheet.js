/* The "Sheet N of 4" guide (_empty.html) sits in the page under the heading and can be closed with ×. A small
   "Guide" button next to the heading (the element marked data-guide-slot) then brings it back. This browser
   remembers which steps' guides are closed; the next step's guide still opens.
   The demo's Start here sheet starts closed, as just its "Start here" button, until it is opened once.
   Without this script the guide simply stays open. */
(function () {
  "use strict";
  function get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function set(k, v) { try { if (v) localStorage.setItem(k, v); else localStorage.removeItem(k); } catch (e) { /* storage off */ } }
  document.querySelectorAll(".empty.guide").forEach(function (sheet) {
    var step = sheet.getAttribute("data-step") || "", key = "vaundro-guide-closed-" + step;
    var btn = sheet.querySelector(".sheet-close");
    var label = sheet.getAttribute("data-tab");
    var tab = document.createElement("button");
    tab.type = "button"; tab.className = "guide-open";
    tab.textContent = label || (Number(step) > 4 ? "Guide" : "Guide · " + step + " of 4");
    tab.setAttribute("aria-label", label ? "Show the " + label.toLowerCase() + " guide" : "Show the getting started guide");
    if (sheet.id) tab.setAttribute("aria-controls", sheet.id);
    var slot = document.querySelector("[data-guide-slot]");
    if (slot) slot.appendChild(tab); else sheet.parentNode.insertBefore(tab, sheet);
    function show(open) {
      sheet.hidden = !open; tab.hidden = open;
      tab.setAttribute("aria-expanded", String(open));
      set(key, open ? "0" : "1");
    }
    if (btn) { btn.hidden = false; btn.addEventListener("click", function () { show(false); tab.focus(); }); }
    tab.addEventListener("click", function () { show(true); if (btn) btn.focus(); });
    // A sheet marked data-start="closed" (the demo's Start here) begins as its button until opened once.
    var saved = get(key);
    show(saved === null ? sheet.getAttribute("data-start") !== "closed" : saved !== "1");
  });
})();
