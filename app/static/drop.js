/* Drop areas for file pickers (_drop.html). Without this script the covered <input type=file> still
   takes clicks and dropped files; this adds folder drops and a folder button, keeps only the file
   types the form accepts, and shows what was picked. */
(function () {
  "use strict";
  function exts(accept) {
    return accept.split(",").map(function (s) { return s.trim().toLowerCase(); }).filter(function (s) { return s[0] === "."; });
  }
  function fits(file, ok) {
    var n = file.name.toLowerCase();
    if (n[0] === ".") return false; // hidden files such as .DS_Store
    return !ok.length || ok.some(function (e) { return n.slice(-e.length) === e; });
  }
  // Read every file inside dropped folders (and their subfolders).
  function walk(entry, out) {
    return new Promise(function (done) {
      if (entry.isFile) { entry.file(function (f) { out.push(f); done(); }, function () { done(); }); return; }
      if (!entry.isDirectory) { done(); return; }
      var reader = entry.createReader(), all = [];
      (function more() {
        reader.readEntries(function (batch) {
          if (!batch.length) { Promise.all(all.map(function (e) { return walk(e, out); })).then(function () { done(); }); return; }
          all = all.concat(Array.prototype.slice.call(batch)); more();
        }, function () { done(); });
      })();
    });
  }
  document.querySelectorAll(".drop").forEach(function (box) {
    var input = box.querySelector(".drop-input"), picked = box.querySelector(".drop-picked");
    var ok = exts(box.getAttribute("data-accept") || ""), many = input.multiple;
    var folderP = box.nextElementSibling && box.nextElementSibling.classList.contains("drop-folder") ? box.nextElementSibling : null;
    function show(skipped) {
      var names = Array.prototype.map.call(input.files, function (f) { return f.name; });
      var text = names.length ? (names.length === 1 ? names[0] : names.length + " files: " + names.join(", ")) : "";
      if (skipped) text += (text ? ". " : "") + "Left out " + skipped + " file" + (skipped === 1 ? "" : "s") + " of another type.";
      picked.textContent = text;
      box.classList.toggle("has-files", names.length > 0);
    }
    function use(files) {
      var fit = files.filter(function (f) { return fits(f, ok); });
      var keep = many ? fit : fit.slice(0, 1);
      var dt = new DataTransfer();
      keep.forEach(function (f) { dt.items.add(f); });
      input.files = dt.files;
      show(files.length - fit.length);
    }
    input.addEventListener("change", function () { show(0); });
    ["dragenter", "dragover"].forEach(function (t) {
      box.addEventListener(t, function (e) { e.preventDefault(); box.classList.add("over"); });
    });
    ["dragleave", "dragend"].forEach(function (t) {
      box.addEventListener(t, function (e) { if (!box.contains(e.relatedTarget)) box.classList.remove("over"); });
    });
    box.addEventListener("drop", function (e) {
      e.preventDefault(); box.classList.remove("over");
      var items = e.dataTransfer.items, entries = [];
      if (items && items.length && items[0].webkitGetAsEntry) {
        for (var i = 0; i < items.length; i++) { var en = items[i].webkitGetAsEntry && items[i].webkitGetAsEntry(); if (en) entries.push(en); }
        var out = [];
        Promise.all(entries.map(function (en) { return walk(en, out); })).then(function () { use(out); });
      } else {
        use(Array.prototype.slice.call(e.dataTransfer.files));
      }
    });
    if (folderP) {
      var fin = folderP.querySelector(".folder-input");
      folderP.querySelector("button").addEventListener("click", function () { fin.click(); });
      fin.addEventListener("change", function () { use(Array.prototype.slice.call(fin.files)); fin.value = ""; });
    }
  });
})();

/* Boxes that share a name (<details name="...">) open one at a time. Current browsers do this on their
   own; this does the same in older ones. */
(function () {
  "use strict";
  if ("name" in HTMLDetailsElement.prototype) return;
  document.addEventListener("toggle", function (e) {
    var d = e.target, name = d.getAttribute && d.getAttribute("name");
    if (!d.open || !name || d.tagName !== "DETAILS") return;
    document.querySelectorAll("details[name]").forEach(function (o) {
      if (o !== d && o.open && o.getAttribute("name") === name) o.open = false;
    });
  }, true);
})();
