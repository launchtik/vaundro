/* The "Mention…" menu beside a comment box: picking someone types their @name where the cursor is, and the menu
   goes back to "Mention…". Without this script the menu is sent with the form and the server adds the @name. */
(function () {
  "use strict";
  document.addEventListener("change", function (e) {
    var sel = e.target;
    if (!sel.matches || !sel.matches("select.mention-pick")) return;
    var opt = sel.options[sel.selectedIndex], box = document.getElementById(sel.getAttribute("data-mention-for"));
    if (!opt || !opt.value || !box) return;
    var text = opt.getAttribute("data-handle") + " ", at = box.selectionStart, v = box.value;
    if (typeof at !== "number") at = v.length;
    if (at > 0 && !/\s/.test(v.charAt(at - 1))) text = " " + text;
    box.value = v.slice(0, at) + text + v.slice(box.selectionEnd || at);
    box.focus();
    box.selectionStart = box.selectionEnd = at + text.length;
    sel.selectedIndex = 0;
  });
})();
