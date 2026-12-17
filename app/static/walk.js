/* The three steps on an interview while the project is new (transcript.html, "walk"). The server marks step 1
   (select a passage) or step 3 (ask a question, after the first highlight is saved). While the new-highlight box
   is open this marks step 2 (tag and save). × hides the steps for good in this browser. */
(function () {
  var walk = document.querySelector("[data-walk]");
  if (!walk) return;
  var key = "vaundro-walk-closed";
  try { if (localStorage.getItem(key) === "1") { walk.remove(); return; } } catch (e) { /* private mode: keep it */ }
  var x = walk.querySelector(".walk-x");
  x.hidden = false;
  x.addEventListener("click", function () {
    try { localStorage.setItem(key, "1"); } catch (e) { /* ignore */ }
    walk.remove();
  });
  var rows = walk.querySelectorAll("li"), pop = document.getElementById("popover");
  function mark(n) {
    rows.forEach(function (li, i) {
      li.classList.toggle("done", i + 1 < n);
      li.classList.toggle("now", i + 1 === n);
      if (i + 1 === n) li.setAttribute("aria-current", "step"); else li.removeAttribute("aria-current");
    });
  }
  if (pop && walk.getAttribute("data-walk") === "1") {
    new MutationObserver(function () { mark(pop.hidden ? 1 : 2); })
      .observe(pop, { attributes: true, attributeFilter: ["hidden"] });
  }
})();
