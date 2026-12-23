/* Reference and article pages: the contents rail. The section you are
   reading is marked in the contents with a dot, and the rail beside them inks down as you read.
   Only on wide screens, where the contents stay in view (pages.css hides the rail otherwise). */
(function () {
  "use strict";
  var toc = document.querySelector(".toc");
  if (!toc) return;
  // Each contents link points at a section, or at a heading inside one (the article pages).
  var links = [].slice.call(toc.querySelectorAll('a[href^="#"]'));
  var secs = links.map(function (a) {
    var t = document.getElementById(a.getAttribute("href").slice(1));
    return t && t.closest("section");
  });
  links = links.filter(function (a, k) { return secs[k]; });
  secs = secs.filter(Boolean);
  if (!secs.length) return;
  var rider = document.createElement("span");
  rider.className = "rider";
  rider.setAttribute("aria-hidden", "true");
  toc.appendChild(rider);
  var cur = -1, ticking = false;
  function update() {
    ticking = false;
    var line = window.innerHeight * 0.35, i = 0;
    for (var k = 0; k < secs.length; k++) if (secs[k].getBoundingClientRect().top < line) i = k;
    if (i !== cur) {
      links.forEach(function (a, k) { if (a) a.classList.toggle("on", k === i); });
      if (links[i]) rider.style.top = (links[i].offsetTop + links[i].offsetHeight / 2) + "px";
      cur = i;
    }
    var first = secs[0].getBoundingClientRect().top, last = secs[secs.length - 1].getBoundingClientRect().bottom;
    var read = (line - first) / Math.max(1, last - first);
    toc.style.setProperty("--read", Math.max(0, Math.min(1, read)).toFixed(4));
  }
  function ask() { if (!ticking) { ticking = true; requestAnimationFrame(update); } }
  window.addEventListener("scroll", ask, { passive: true });
  window.addEventListener("resize", function () { cur = -1; ask(); });
  update();
})();
