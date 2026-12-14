/* Eased scroll for links to sections on this page (#pricing, #waitlist, #top).
   Lands below the sticky top bar, updates the address, and moves focus for keyboard
   and screen-reader users. With "reduce motion" on, it jumps as before.
   The address changes before the page moves, so the browser's Back button returns to
   where the visitor was when they clicked. */
(function () {
  var reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
  function ease(t) { return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; }
  function offset() {
    var top = document.querySelector(".top"), h = top ? top.offsetHeight : 0;
    /* Full-screen sections (home page) start right under the top bar. */
    return document.documentElement.classList.contains("fp") ? h : h + 16;
  }
  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest('a[href^="#"]');
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var id = a.getAttribute("href").slice(1), el = id ? document.getElementById(id) : null;
    if (!el) return;
    e.preventDefault();
    var start = window.scrollY;
    // Layout position, not the on-screen one: content that is still fading in is moved a
    // little, and that must not change where the page stops. Measured again on every
    // frame, in case an image loads on the way and moves the section.
    function target() {
      if (id === "top") return 0;
      var t = 0;
      for (var n = el; n; n = n.offsetParent) t += n.offsetTop;
      return Math.max(0, Math.min(t - offset(), document.documentElement.scrollHeight - window.innerHeight));
    }
    var end = target();
    // A new history entry now, while the browser still records where the visitor is.
    if (location.hash !== "#" + id) history.pushState(null, "", "#" + id);
    var done = function () {
      if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "-1");
      el.focus({ preventScroll: true });
    };
    if (reduce.matches || Math.abs(end - start) < 2) { window.scrollTo({ top: end, behavior: "instant" }); done(); return; }
    var dur = Math.min(1100, Math.max(550, Math.abs(end - start) * 0.35)), t0 = null;
    /* Snapping would pull each frame of the eased scroll back; turn it off until it lands. */
    document.documentElement.style.scrollBehavior = "auto";
    document.documentElement.classList.add("snap-off");
    function step(now) {
      if (t0 === null) t0 = now;
      var t = Math.min(1, (now - t0) / dur);
      if (t > 0) end = target();
      window.scrollTo(0, start + (end - start) * ease(t));
      if (t < 1) requestAnimationFrame(step);
      else { document.documentElement.style.scrollBehavior = ""; document.documentElement.classList.remove("snap-off"); done(); }
    }
    requestAnimationFrame(step);
  });
})();
