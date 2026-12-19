/* Ask AI answers (.answer.chat): the quotes are not listed under the answer. Each one shows in a card over the
   page while the pointer or focus is on its [n] or its source chip. A click on a chip, or on an [n] whose quote is
   no longer in its interview, keeps the card open (that is how Save as highlight is reached with a mouse; on a
   touch screen the first tap on an [n] opens it, the second follows the link). Escape or a click elsewhere closes it.
   The list stays in the page, hidden from sight only: screen readers read it, and it shows while focus is inside
   it, so keyboard users reach its buttons. Without this script the list shows as before. */
(function () {
  "use strict";
  var answers = document.querySelectorAll(".answer.chat");
  if (!answers.length) return;
  [].forEach.call(answers, function (art) {
    art.classList.add("js-pop");
    [].forEach.call(art.querySelectorAll(".cite[title]"), function (a) { a.removeAttribute("title"); });   // the card replaces it
  });

  var pop = document.createElement("div");
  pop.className = "cite-pop";
  pop.hidden = true;
  pop.setAttribute("aria-hidden", "true");          // a copy of a quote in the list, which is what assistive tech reads
  document.body.appendChild(pop);
  var from = null, pinned = false, timer = 0, touch = false;
  var MARK = ".answer.chat .cite, .answer.chat .cite-chips .src";

  function num(a) { return a.classList.contains("src") ? a.querySelector("b").textContent : (a.textContent.match(/\d+/) || [""])[0]; }
  function quoteFor(a) {                            // the list item an [n] or a chip stands for, found through the chip
    var chips = a.closest(".answer.chat").querySelectorAll(".cite-chips .src"), n = num(a);
    for (var i = 0; i < chips.length; i++) if (num(chips[i]) === n) return document.getElementById(chips[i].getAttribute("href").slice(1));
    return null;
  }
  function place() {
    var r = from.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight;
    pop.style.left = Math.max(12, Math.min(r.left - 16, window.innerWidth - w - 12)) + "px";
    pop.style.top = (r.bottom + 8 + h > window.innerHeight && r.top - 8 - h > 0 ? r.top - 8 - h : r.bottom + 8) + "px";
  }
  function show(a, pin) {
    var li = quoteFor(a);
    if (!li) return false;
    clearTimeout(timer);
    if (from !== a) {
      pop.innerHTML = li.innerHTML;
      [].forEach.call(pop.querySelectorAll("a, button, input, select, textarea"), function (el) { el.tabIndex = -1; });
      from = a;
    }
    pinned = pinned || !!pin;
    pop.classList.toggle("pinned", pinned);
    pop.hidden = false;
    place();
    return true;
  }
  function hide() { clearTimeout(timer); pop.hidden = true; from = null; pinned = false; }
  function later() { if (!pinned) { clearTimeout(timer); timer = setTimeout(hide, 200); } }

  document.addEventListener("pointerdown", function (e) { touch = e.pointerType === "touch"; }, true);
  document.addEventListener("pointerover", function (e) {
    if (e.pointerType === "touch") return;
    if (pop.contains(e.target)) { clearTimeout(timer); return; }
    var a = e.target.closest && e.target.closest(MARK);
    if (a && !(pinned && from === a)) { if (pinned && from !== a) pinned = false; show(a, false); }
  });
  document.addEventListener("pointerout", function (e) {
    if (e.pointerType === "touch") return;
    if (pop.contains(e.target) || (e.target.closest && e.target.closest(MARK))) later();
  });
  document.addEventListener("focusin", function (e) { var a = e.target.closest && e.target.closest(MARK); if (a) show(a, false); });
  document.addEventListener("focusout", function (e) { if (e.target.closest && e.target.closest(MARK)) later(); });
  document.addEventListener("click", function (e) {
    if (pop.contains(e.target)) return;
    var a = e.target.closest && e.target.closest(MARK);
    if (!a) { if (!pop.hidden) hide(); return; }
    var local = a.getAttribute("href").charAt(0) === "#";
    if (local || (touch && !(from === a && !pop.hidden))) {
      e.preventDefault();
      if (from === a && pinned) hide(); else { pinned = false; show(a, true); }
    }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && !pop.hidden) { var a = from; hide(); if (a) a.focus(); }
  });
  window.addEventListener("scroll", function () { if (from) place(); }, { passive: true });
  window.addEventListener("resize", function () { if (from) place(); });

  // Arriving at a quote's address (#c-…): open it over its chip.
  var target = location.hash && document.getElementById(location.hash.slice(1));
  if (target && target.closest(".answer.chat .citations")) {
    var chip = target.closest(".answer.chat").querySelector('.cite-chips .src[href="' + location.hash + '"]');
    if (chip) { chip.scrollIntoView({ block: "center" }); show(chip, true); }
  }
})();
