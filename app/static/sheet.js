/* The floating "Sheet N of 4" guide (_empty.html) can be closed with ×. A small "Guide" tab then stays in
   the corner to bring it back. This browser remembers which steps' guides are closed; the next step's
   guide still opens.
   The demo's Start here sheet starts closed, as just its tab, so it doesn't cover the page. Without this script the guide simply stays open. */
(function () {
  "use strict";
  function get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function set(k, v) { try { if (v) localStorage.setItem(k, v); else localStorage.removeItem(k); } catch (e) { /* storage off */ } }
  document.querySelectorAll(".empty.floating").forEach(function (sheet) {
    var step = sheet.getAttribute("data-step") || "", key = "vaundro-guide-closed-" + step;
    var btn = sheet.querySelector(".sheet-close");
    var tab = document.createElement("button");
    tab.type = "button"; tab.className = "guide-tab";
    var label = sheet.getAttribute("data-tab");
    tab.innerHTML = '<span aria-hidden="true"></span>' + (label || "Guide · " + step + " of 4");
    tab.setAttribute("aria-label", label ? "Show the " + label.toLowerCase() + " guide" : "Show the getting started guide");
    sheet.parentNode.insertBefore(tab, sheet.nextSibling);
    function show(open) {
      sheet.hidden = !open; tab.hidden = open;
      set(key, open ? "0" : "1");
      room();
    }
    // While the guide floats over the page (wide screens), or its closed tab sits in the corner (any width), leave
    // that much room at the end of the page and the side column, so the last row can be scrolled out from under it.
    function room() {
      var el = !sheet.hidden ? sheet : !tab.hidden ? tab : null;
      var floats = el && getComputedStyle(el).position === "fixed";
      var r = floats ? window.innerHeight - el.getBoundingClientRect().top : 0;
      document.documentElement.style.setProperty("--sheet-room", Math.ceil(r) + "px");
    }
    window.addEventListener("resize", room);
    if (window.ResizeObserver) new ResizeObserver(room).observe(sheet);
    if (btn) { btn.hidden = false; btn.addEventListener("click", function () { show(false); tab.focus(); }); }
    tab.addEventListener("click", function () { show(true); if (btn) btn.focus(); });
    // A sheet marked data-start="closed" (the demo's Start here) begins as its one-line tab until opened once.
    var saved = get(key);
    show(saved === null ? sheet.getAttribute("data-start") !== "closed" : saved !== "1");
  });
})();
