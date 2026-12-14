// Correct page: save one line without reloading the page, so edits typed in other lines stay.
// Without this script each line's form still works on its own (a full page load).
(function () {
  var list = document.querySelector("section.correct ol.lines");
  if (!list || !window.fetch || !window.DOMParser) return;
  var leaving = false;

  function fields(form) {
    return Array.prototype.slice.call(form.querySelectorAll("textarea[name=text], input[name=speaker]"));
  }
  function changed(form) {
    return fields(form).some(function (f) { return f.value !== f.defaultValue; });
  }
  function mark(form) {
    var li = form.closest("li");
    if (li) li.classList.toggle("unsaved", changed(form));
  }
  function swap(selector, doc) {
    var mine = document.querySelector(selector), fresh = doc.querySelector(selector);
    if (mine && fresh) mine.replaceWith(document.importNode(fresh, true));
    else if (mine) mine.remove();
    else if (fresh) {
      var after = document.querySelector("section.correct");
      if (after) after.parentNode.insertBefore(document.importNode(fresh, true), after);
    }
  }

  list.addEventListener("input", function (e) {
    if (e.target.form) mark(e.target.form);
  });

  window.addEventListener("beforeunload", function (e) {
    if (leaving || !list.querySelector("li.unsaved")) return;
    e.preventDefault();
    e.returnValue = "";
  });

  list.addEventListener("submit", function (e) {
    var form = e.target, li = form.closest("li");
    if (!li || !li.id) return;
    e.preventDefault();
    var button = form.querySelector("button");
    if (button) button.disabled = true;
    var before = fields(form).map(function (f) { return f.defaultValue; });
    fetch(form.action, { method: "POST", body: new FormData(form), credentials: "same-origin" })
      .then(function (r) {
        if (!r.ok) throw new Error("save failed");
        return r.text();
      })
      .then(function (html) {
        var doc = new DOMParser().parseFromString(html, "text/html");
        if (!doc.querySelector("section.correct")) throw new Error("not the correct page"); // signed out, etc.
        var fresh = doc.getElementById(li.id);
        if (fresh) {
          var after = fields(fresh.querySelector("form")).map(function (f) { return f.value; });
          var saved = after.some(function (v, i) { return v !== before[i]; });
          var asked = fields(form).some(function (f, i) { return f.value !== before[i]; });
          if (saved || !asked) {
            li.replaceWith(document.importNode(fresh, true));
          } else if (button) {
            button.disabled = false; // not saved (the notice says why): keep what was typed
          }
        } else {
          li.remove(); // "only the lines to check": this one is checked now
        }
        swap("main > p.flash", doc);
        swap("section.correct > p.actions", doc);
        swap("#speaker-names", doc);
        var notice = document.querySelector("main > p.flash");
        if (notice) notice.setAttribute("tabindex", "-1");
      })
      .catch(function () {
        leaving = true;
        form.submit(); // fall back to a normal save
      });
  });
})();
