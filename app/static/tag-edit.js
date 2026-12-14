/* Edit tags (project page): one Save tags button saves every row. A row with changes not yet saved is marked, the
   button says how many there are, and leaving the page with unsaved changes asks first (as the Correct page does).
   Without this script the form still saves all rows; only the marks and the question are missing. */
(function () {
  "use strict";
  var form = document.getElementById("tag-edits");
  if (!form) return;
  var box = form.closest(".tag-edit"), note = form.querySelector(".tag-unsaved"), leaving = false;

  function changed(row) {
    return Array.prototype.some.call(row.querySelectorAll("input[data-was]"), function (f) {
      var was = f.getAttribute("data-was");
      if (f.type === "radio") return f.checked && f.value.toLowerCase() !== was.toLowerCase();
      return f.type === "color" ? f.value.toLowerCase() !== was.toLowerCase() : f.value !== was;
    });
  }
  function update() {
    var n = 0;
    box.querySelectorAll(".tag-row").forEach(function (row) {
      var c = changed(row);
      row.classList.toggle("unsaved", c);
      if (c) n++;
    });
    if (note) note.textContent = n ? n + (n === 1 ? " tag changed, not saved yet" : " tags changed, not saved yet") : "";
    return n;
  }
  box.addEventListener("input", update);
  box.addEventListener("change", update);
  form.addEventListener("submit", function () { leaving = true; });
  window.addEventListener("beforeunload", function (e) {
    if (leaving || !box.querySelector(".tag-row.unsaved")) return;
    e.preventDefault();
    e.returnValue = "";
  });
  // Back after a refused save: the page shows what was typed, which is still not saved.
  update();
})();
