/* Drop areas for file pickers (_drop.html). Without this script the covered <input type=file> still
   takes clicks and dropped files; this adds folder drops and a folder button, keeps only the file
   types the form accepts, and shows what was picked. */
(function () {
  "use strict";
  function exts(accept) {
    return accept.split(",").map(function (s) { return s.trim().toLowerCase(); }).filter(function (s) { return s[0] === "."; });
  }
  // "audio/*" and "video/*" in the accept list: the picker offers any such file, so a drop takes them too
  // (a recording ending in .aiff or .caf was left out as "of another type").
  function kinds(accept) {
    return accept.split(",").map(function (s) { return s.trim().toLowerCase(); }).filter(function (s) { return /^[a-z]+\/\*$/.test(s); })
      .map(function (s) { return s.slice(0, -1); });
  }
  function fits(file, ok, types) {
    var n = file.name.toLowerCase(), t = (file.type || "").toLowerCase();
    if (n[0] === ".") return false; // hidden files such as .DS_Store
    if (types.some(function (k) { return t.indexOf(k) === 0; })) return true;
    return !(ok.length || types.length) || ok.some(function (e) { return n.slice(-e.length) === e; });
  }
  function mb(bytes) { return Math.ceil(bytes / 1000000) + " MB"; }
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
    var ok = exts(box.getAttribute("data-accept") || ""), types = kinds(box.getAttribute("data-accept") || "");
    var max = parseInt(box.getAttribute("data-max-bytes") || "0", 10), many = input.multiple;
    var folderP = box.nextElementSibling && box.nextElementSibling.classList.contains("drop-folder") ? box.nextElementSibling : null;
    function show(skipped) {
      var names = Array.prototype.map.call(input.files, function (f) { return f.name; });
      var text = names.length ? (names.length === 1 ? names[0] : names.length + " files: " + names.join(", ")) : "";
      if (skipped) text += (text ? ". " : "") + "Left out " + skipped + " file" + (skipped === 1 ? "" : "s") + " of another type.";
      // Say a file is over the server's limit before it is sent, not after minutes of uploading.
      var big = max ? Array.prototype.filter.call(input.files, function (f) { return f.size > max; }) : [];
      var over = big.length ? big[0].name + " is " + mb(big[0].size) + ", and the most this server accepts is " + mb(max) + "." + (box.getAttribute("data-too-big") ? " " + box.getAttribute("data-too-big") : "") : "";
      input.setCustomValidity(over);
      if (over) text = names.length === 1 ? over : text + ". " + over;
      picked.textContent = text;
      box.classList.toggle("too-big", !!over);
      box.classList.toggle("has-files", names.length > 0);
    }
    function use(files) {
      var fit = files.filter(function (f) { return fits(f, ok, types); });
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

