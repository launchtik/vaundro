/* Dovetail export converter (dovetail-export-converter.html). Runs only in the browser: files are read
   with FileReader and the result is offered as a download made from a Blob, so nothing is uploaded.
   Turns a Dovetail highlights CSV, or highlights JSON from Dovetail's API (GET /v1/highlights), into
   a CSV whose headers Vaundro's importer (app/importers/dovetail_csv.py) reads without any mapping.
   The pure functions at the top are also loaded by tests/test_dovetail_converter.py through Node. */
(function (root) {
  "use strict";

  // Same table as HEADER_ALIASES in app/importers/dovetail_csv.py (a test keeps them equal).
  var ALIASES = {
    text: ["highlight", "highlight text", "highlight content", "text", "content", "quote", "excerpt", "body"],
    title: ["title", "highlight title", "name", "summary"],
    tags: ["tags", "tag", "tag names", "tag name", "labels", "label", "themes"],
    transcript: ["note", "note title", "note name", "source", "source title", "document", "document title",
                 "data", "data title", "transcript", "transcript title", "interview", "file", "file name"],
    note: ["description", "notes", "comment", "comments", "memo"],
    participant: ["participant", "participants", "person", "customer", "interviewee", "speaker"],
    id: ["id", "highlight id", "uuid"],
    url: ["url", "link", "highlight url", "highlight link"],
    created: ["created", "created at", "created date", "date"],
    start: ["start", "start time", "timestamp", "start timestamp", "starts at", "time"],
    end: ["end", "end time", "end timestamp", "ends at"]
  };
  var FIELDS = Object.keys(ALIASES);
  // Output headers: each is an alias of its own field only, so Vaundro maps them one to one.
  var OUT = { text: "Highlight", title: "Title", tags: "Tags", transcript: "Transcript", note: "Description",
              participant: "Participant", id: "ID", url: "URL", created: "Created", start: "Start", end: "End" };

  function norm(h) { return String(h).trim().toLowerCase().replace(/[\s_\-]+/g, " ").trim(); }

  function parseCSV(text) {
    text = String(text).replace(/^\uFEFF/, "");
    var first = text.slice(0, 8192).split(/\r?\n/)[0] || "";
    var delim = [",", ";", "\t"].sort(function (a, b) { return first.split(b).length - first.split(a).length; })[0];
    var rows = [], row = [], cell = "", q = false;
    for (var i = 0; i < text.length; i++) {
      var c = text[i];
      if (q) {
        if (c === '"') { if (text[i + 1] === '"') { cell += '"'; i++; } else q = false; }
        else cell += c;
      } else if (c === '"' && cell === "") q = true;
      else if (c === delim) { row.push(cell); cell = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && text[i + 1] === "\n") i++;
        row.push(cell); rows.push(row); row = []; cell = "";
      } else cell += c;
    }
    if (cell !== "" || row.length) { row.push(cell); rows.push(row); }
    return rows.filter(function (r) { return r.some(function (v) { return v.trim() !== ""; }); });
  }

  function detect(headers) {
    var byNorm = {}, used = {}, mapping = {};
    headers.forEach(function (h, i) { if (h && !(norm(h) in byNorm)) byNorm[norm(h)] = i; });
    FIELDS.forEach(function (f) {
      for (var k = 0; k < ALIASES[f].length; k++) {
        var i = byNorm[ALIASES[f][k]];
        if (i !== undefined && !used[i]) { mapping[f] = i; used[i] = true; return; }
      }
    });
    return mapping;
  }

  function splitTags(cell) {
    if (!cell) return [];
    var parts = /[;|\n]/.test(cell) ? cell.split(/[;|\n]/) : cell.split(",");
    return parts.map(function (p) { return p.trim().replace(/^"+|"+$/g, "").trim(); }).filter(Boolean);
  }

  // CSV text -> {headers, rows (arrays)}. mapping: field -> column index.
  function fromCSV(text, mapping) {
    var all = parseCSV(text);
    if (!all.length) throw new Error("This file is empty.");
    var headers = all[0].map(function (h) { return h.trim(); });
    var m = mapping || detect(headers);
    var out = [], skipped = 0;
    all.slice(1).forEach(function (r) {
      var get = function (f) { return m[f] === undefined ? "" : (r[m[f]] || "").trim(); };
      if (!get("text")) { skipped++; return; }
      var h = {};
      FIELDS.forEach(function (f) { h[f] = get(f); });
      h.tags = splitTags(h.tags);
      out.push(h);
    });
    return { headers: headers, mapping: m, highlights: out, skipped: skipped };
  }

  function items(json) {
    if (Array.isArray(json)) return [].concat.apply([], json.map(items));
    if (json && Array.isArray(json.data)) return json.data;
    if (json && json.data && typeof json.data === "object") return [json.data];  // one "Get highlight" answer
    return [];
  }

  // API JSON (one page, a list of pages, or a bare list) -> highlights. notesJson maps note_id to a title.
  function fromAPI(highlightsJson, notesJson) {
    var titles = {};
    items(notesJson || []).forEach(function (n) { if (n && n.id) titles[n.id] = n.title || ""; });
    var list = items(highlightsJson).filter(function (h) { return h && (!h.type || h.type === "highlight"); });
    if (!list.length) throw new Error("No highlights found. Use the JSON that Dovetail's API returns for GET /v1/highlights.");
    // shortcut: Dovetail's API docs don't give the unit of start_time and end_time; we read seconds, and
    // milliseconds only when a value is longer than a day. Fix once a real answer shows the unit.
    var ms = list.some(function (h) { return (h.end_time || h.start_time || 0) > 86400; });
    var t = function (v) { return typeof v === "number" ? String(ms ? v / 1000 : v) : ""; };
    var skipped = 0, out = [];
    list.forEach(function (h) {
      var text = (h.text || "").trim();
      if (!text) { skipped++; return; }
      out.push({ text: text, title: "", note: "", participant: "",
                 tags: (h.tags || []).map(function (g) { return (g && g.title || "").trim(); }).filter(Boolean),
                 transcript: titles[h.note_id] || "", id: h.id || "", url: h.url || "",
                 created: h.created_at || "", start: t(h.start_time), end: t(h.end_time) });
    });
    return { highlights: out, skipped: skipped, unnamed: out.filter(function (h) { return !h.transcript; }).length };
  }

  function cell(v) { v = String(v == null ? "" : v); return /[",\r\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }

  function toVaundroCSV(highlights) {
    var lines = [FIELDS.map(function (f) { return OUT[f]; }).join(",")];
    highlights.forEach(function (h) {
      lines.push(FIELDS.map(function (f) {
        // Vaundro splits the tag cell on ";", so a ";" or "|" inside one tag name becomes ",".
        return cell(f === "tags" ? h.tags.map(function (g) { return g.replace(/[;|\n]/g, ","); }).join("; ") : h[f]);
      }).join(","));
    });
    return lines.join("\r\n") + "\r\n";
  }

  var api = { ALIASES: ALIASES, OUT: OUT, parseCSV: parseCSV, detect: detect, fromCSV: fromCSV, fromAPI: fromAPI,
              toVaundroCSV: toVaundroCSV };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }
  root.DovetailConvert = api;
})(this);

/* The page: read the files, show what was found, offer the download. */
(function () {
  "use strict";
  if (typeof document === "undefined") return;
  var form = document.getElementById("conv");
  if (!form) return;
  var C = window.DovetailConvert;
  var $ = function (id) { return document.getElementById(id); };
  var result = $("conv-result"), mapBox = $("conv-map"), err = $("conv-error");
  var LABELS = { text: "Highlight text (needed)", title: "Title", tags: "Tags", transcript: "Interview or note name",
                 note: "Description", participant: "Participant", id: "Dovetail id", url: "Link", created: "Created",
                 start: "Start time", end: "End time" };
  var csvText = null, csvHeaders = null, url = null;

  function read(file) {
    return new Promise(function (ok, no) {
      var r = new FileReader();
      r.onload = function () { ok(r.result); };
      r.onerror = function () { no(new Error("Couldn't read " + file.name + ".")); };
      r.readAsText(file);
    });
  }
  function fail(msg) { err.textContent = msg; err.hidden = false; result.hidden = true; }
  function plural(n, one, many) { return n + " " + (n === 1 ? one : (many || one + "s")); }

  function show(res, name) {
    err.hidden = true;
    if (!res.highlights.length) return fail("No highlights with text in this file. Pick the column that holds the quotes.");
    if (url) URL.revokeObjectURL(url);
    url = URL.createObjectURL(new Blob([C.toVaundroCSV(res.highlights)], { type: "text/csv;charset=utf-8" }));
    var a = $("conv-download");
    a.href = url;
    a.download = name;
    var tags = {};
    res.highlights.forEach(function (h) { h.tags.forEach(function (g) { tags[g.toLowerCase()] = 1; }); });
    var lines = [plural(res.highlights.length, "highlight") + ", " + plural(Object.keys(tags).length, "tag") + "."];
    if (res.skipped) lines.push(plural(res.skipped, "row") + " had no highlight text and were left out.");
    if (res.unnamed) lines.push(plural(res.unnamed, "highlight") + " name no interview. Add the notes file to fill in names, or Vaundro will place them by finding the quote.");
    $("conv-summary").textContent = lines.join(" ");
    var body = $("conv-preview");
    body.textContent = "";
    res.highlights.slice(0, 5).forEach(function (h) {
      var tr = document.createElement("tr");
      [h.text, h.tags.join(", "), h.transcript].forEach(function (v) {
        var td = document.createElement("td");
        td.textContent = v.length > 140 ? v.slice(0, 140) + "…" : v;
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
    result.hidden = false;
  }

  function drawMap(headers, mapping) {
    mapBox.textContent = "";
    Object.keys(LABELS).forEach(function (f) {
      var label = document.createElement("label"), sel = document.createElement("select");
      label.textContent = LABELS[f];
      sel.name = f;
      sel.appendChild(new Option("Not in this file", ""));
      headers.forEach(function (h, i) { sel.appendChild(new Option(h || "(no name)", String(i), false, mapping[f] === i)); });
      label.appendChild(sel);
      mapBox.appendChild(label);
    });
    mapBox.hidden = false;
  }

  function currentMap() {
    var m = {};
    [].forEach.call(mapBox.querySelectorAll("select"), function (s) { if (s.value !== "") m[s.name] = +s.value; });
    return m;
  }

  mapBox.addEventListener("change", function () {
    try { show(C.fromCSV(csvText, currentMap()), "vaundro-highlights.csv"); } catch (e) { fail(e.message); }
  });

  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var main = $("conv-file").files[0], notes = $("conv-notes").files[0];
    if (!main) return fail("Choose your Dovetail export first.");
    mapBox.hidden = true;
    Promise.all([read(main), notes ? read(notes) : Promise.resolve(null)]).then(function (t) {
      var text = t[0].replace(/^\uFEFF/, ""), first = text.trim()[0];
      if (first === "{" || first === "[") {
        var parse = function (s, which) {
          try { return JSON.parse(s); } catch (e) { throw new Error("The " + which + " file isn't valid JSON."); }
        };
        show(C.fromAPI(parse(text, "highlights"), t[1] ? parse(t[1], "notes") : null), "vaundro-highlights.csv");
      } else {
        csvText = text;
        var res = C.fromCSV(text);
        csvHeaders = res.headers;
        drawMap(csvHeaders, res.mapping);
        if (res.mapping.text === undefined) return fail("Couldn't tell which column holds the highlight text. Pick it below.");
        show(res, "vaundro-highlights.csv");
      }
    }).catch(function (e) { fail(e.message); });
  });
})();
