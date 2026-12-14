/* Small pieces of the Vaundro look in place of the browser's own: a confirm box for deleting, a suggestion list
   for tag fields, and a month calendar for date fields. Each one leaves the plain form as it is underneath, so
   without this script the forms still send what they always sent. */
(function () {
  "use strict";
  var MARGIN = 8, seq = 0;

  // The top bar stays at the top of the screen on wider screens (and the Transcript/Highlights switch on phones):
  // nothing that pops up goes under them.
  function topLimit() {
    var limit = MARGIN;
    document.querySelectorAll("header.top, .view-switch").forEach(function (el) {
      var cs = getComputedStyle(el), b = el.getBoundingClientRect();
      if ((cs.position === "sticky" || cs.position === "fixed") && cs.display !== "none" && b.top <= 1) limit = Math.max(limit, b.bottom + 4);
    });
    return limit;
  }
  // A pop-up under (or, with no room below, above) the element it belongs to, kept inside the window.
  // Returns false when that element has gone under the top bar or off the screen.
  function placeUnder(pop, anchor, minWidth) {
    var r = anchor.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = window.innerHeight;
    var limit = topLimit();
    if (r.bottom < limit || r.top > vh) return false;
    pop.style.maxHeight = "";
    var want = Math.min(pop.scrollHeight + 2, vh * 0.6);
    var below = vh - r.bottom - MARGIN, above = r.top - limit - 4;
    var up = below < want && above > below;
    var h = Math.max(Math.min(want, up ? above : below), 0);
    pop.style.maxHeight = h + "px";
    pop.style.top = (up ? r.top - 4 - Math.min(h, pop.offsetHeight) : r.bottom + 4) + "px";
    if (minWidth) pop.style.minWidth = Math.min(r.width, vw - 2 * MARGIN) + "px";
    pop.style.left = Math.max(MARGIN, Math.min(r.left, vw - MARGIN - pop.offsetWidth)) + "px";
    pop.classList.toggle("up", up);
    return true;
  }
  // The words of a field's <label>, without the fields and buttons inside it.
  function labelText(field) {
    var own = field.getAttribute("aria-label");
    if (own) return own;
    var lab = field.labels && field.labels[0];
    if (!lab) return "";
    var copy = lab.cloneNode(true);
    copy.querySelectorAll("input, select, textarea, button, [hidden], .vd-date").forEach(function (el) { el.remove(); });
    return copy.textContent.replace(/\s+/g, " ").trim();
  }

  /* 1. Confirm box. A form (or its button) with data-confirm="Delete this transcript?" asks first, in a small
        dialog: the question, an optional sentence (data-confirm-text), Cancel and a button that names the action
        (data-confirm-action). Cancel has focus; Escape or a click outside cancels; focus goes back to the button
        that was pressed. Without the script the form is sent straight away, as the server expects. */
  var dlg = null;
  function confirmBox() {
    if (dlg) return dlg;
    dlg = document.createElement("dialog");
    dlg.className = "vd-confirm";
    dlg.setAttribute("aria-labelledby", "vd-confirm-title");
    dlg.setAttribute("aria-describedby", "vd-confirm-text");
    dlg.innerHTML = '<div class="vd-confirm-box"><h2 id="vd-confirm-title" class="vd-confirm-title"></h2>' +
      '<p id="vd-confirm-text" class="vd-confirm-text"></p><div class="vd-confirm-actions">' +
      '<button type="button" class="secondary" value="cancel">Cancel</button>' +
      '<button type="button" class="vd-confirm-go" value="ok"></button></div></div>';
    document.body.appendChild(dlg);
    // A click on the dialog itself, not on its box, is a click on the dimmed page around it.
    dlg.addEventListener("click", function (e) {
      if (e.target === dlg) dlg.close("cancel");
      else if (e.target.closest("button[value]")) dlg.close(e.target.closest("button[value]").value);
    });
    dlg.addEventListener("cancel", function (e) { e.preventDefault(); dlg.close("cancel"); });
    // Tab goes round the two buttons instead of out to the browser's own bar.
    dlg.addEventListener("keydown", function (e) {
      if (e.key !== "Tab") return;
      var b = dlg.querySelectorAll("button"), first = b[0], last = b[b.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    });
    return dlg;
  }
  function ask(opts, done) {
    if (typeof HTMLDialogElement !== "function") { done(window.confirm(opts.title + (opts.text ? "\n\n" + opts.text : ""))); return; }
    var d = confirmBox(), back = opts.from || document.activeElement;
    d.querySelector(".vd-confirm-title").textContent = opts.title;
    var p = d.querySelector(".vd-confirm-text");
    p.textContent = opts.text || ""; p.hidden = !opts.text;
    if (opts.text) d.setAttribute("aria-describedby", "vd-confirm-text"); else d.removeAttribute("aria-describedby");
    d.querySelector(".vd-confirm-go").textContent = opts.action || "Delete";
    d.returnValue = "";
    d.addEventListener("close", function onClose() {
      d.removeEventListener("close", onClose);
      if (back && back.isConnected && back.focus) back.focus({ preventScroll: true });
      done(d.returnValue === "ok");
    });
    d.showModal();
    d.querySelector("button[value=cancel]").focus();
  }
  window.vaundroConfirm = ask;
  // Before every other submit handler (place.js remembers the pressed button only for a form that is really sent).
  window.addEventListener("submit", function (e) {
    var form = e.target, b = e.submitter && form.contains(e.submitter) ? e.submitter : null;
    var src = b && b.hasAttribute("data-confirm") ? b : form.hasAttribute("data-confirm") ? form : null;
    if (!src) return;
    if (form.dataset.vdConfirmed) { delete form.dataset.vdConfirmed; return; }
    e.preventDefault();
    e.stopImmediatePropagation();
    ask({ title: src.getAttribute("data-confirm"), text: src.getAttribute("data-confirm-text"),
          action: src.getAttribute("data-confirm-action"), from: b || form.querySelector("button") }, function (ok) {
      if (!ok) return;
      form.dataset.vdConfirmed = "1";
      if (form.requestSubmit) form.requestSubmit(b || undefined); else form.submit();
    });
  }, true);

  /* 2. Tag suggestions. A field with list="taglist" (or data-suggest="taglist") gets a list of the <datalist>'s
        names in the Vaundro style while you type: every name that has the typed letters in it, in the list's
        own order. Arrows move, Enter picks, Escape closes. A field with data-multi takes names separated by
        commas and suggests for the name after the last comma. The <datalist> stays for pages without the script. */
  function suggest(field) {
    if (field.dataset.vdSuggest) return;
    var source = document.getElementById(field.getAttribute("list") || field.dataset.suggest);
    if (!source) return;
    field.dataset.vdSuggest = "1";
    field.removeAttribute("list");  // the browser's own list would show as well
    var id = "vd-suggest-" + (++seq), multi = field.hasAttribute("data-multi");
    var list = document.createElement("ul");
    list.className = "vd-select-list vd-suggest";
    list.id = id;
    list.setAttribute("role", "listbox");
    list.setAttribute("aria-label", "Tags");
    list.hidden = true;
    list.addEventListener("mousedown", function (e) { e.preventDefault(); });  // keep focus in the field
    document.body.appendChild(list);
    field.setAttribute("role", "combobox");
    field.setAttribute("aria-autocomplete", "list");
    field.setAttribute("aria-expanded", "false");
    field.setAttribute("aria-controls", id);
    field.setAttribute("autocomplete", "off");
    var active = -1, shown = [];

    function names() { return Array.prototype.map.call(source.options, function (o) { return o.value; }).filter(Boolean); }
    function parts() {
      var v = field.value, cut = multi ? v.lastIndexOf(",") + 1 : 0;
      return { before: v.slice(0, cut), query: v.slice(cut).trim(),
               taken: multi ? v.slice(0, cut).split(",").map(function (s) { return s.trim().toLowerCase(); }) : [] };
    }
    function build(all) {
      var p = parts(), q = all ? "" : p.query.toLowerCase();
      shown = names().filter(function (n) {
        var l = n.toLowerCase();
        return p.taken.indexOf(l) < 0 && (!q || l.indexOf(q) >= 0);
      });
      list.textContent = "";
      shown.forEach(function (n, i) {
        var li = document.createElement("li"), at = q ? n.toLowerCase().indexOf(q) : -1;
        li.id = id + "-" + i;
        li.setAttribute("role", "option");
        li.setAttribute("aria-selected", "false");
        if (at >= 0) {
          li.appendChild(document.createTextNode(n.slice(0, at)));
          var m = document.createElement("span"); m.className = "vd-match"; m.textContent = n.slice(at, at + q.length);
          li.appendChild(m);
          li.appendChild(document.createTextNode(n.slice(at + q.length)));
        } else li.textContent = n;
        li.addEventListener("click", function () { pick(i); });
        li.addEventListener("mousemove", function () { if (active !== i) setActive(i, false); });
        list.appendChild(li);
      });
      active = -1;
      field.removeAttribute("aria-activedescendant");
    }
    function setActive(i, scroll) {
      var items = list.children;
      if (active >= 0 && items[active]) { items[active].classList.remove("active"); items[active].setAttribute("aria-selected", "false"); }
      active = i;
      if (i < 0 || !items[i]) { active = -1; field.removeAttribute("aria-activedescendant"); return; }
      items[i].classList.add("active");
      items[i].setAttribute("aria-selected", "true");
      field.setAttribute("aria-activedescendant", items[i].id);
      if (scroll !== false) {
        var top = items[i].offsetTop, bottom = top + items[i].offsetHeight;
        if (top < list.scrollTop) list.scrollTop = top;
        else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight;
      }
    }
    function isOpen() { return !list.hidden; }
    function place() {
      if (!isOpen()) return;
      list.style.fontSize = getComputedStyle(field).fontSize;
      list.style.maxWidth = Math.min(document.documentElement.clientWidth - 2 * MARGIN, 24 * 16) + "px";
      if (!placeUnder(list, field, true)) close();
    }
    function open(all) {
      build(all);
      if (!shown.length) { close(); return; }
      if (!isOpen()) {
        list.hidden = false;
        field.setAttribute("aria-expanded", "true");
        window.addEventListener("scroll", onScroll, true);
        window.addEventListener("resize", place);
      }
      place();
    }
    function close() {
      if (!isOpen()) return;
      list.hidden = true;
      field.setAttribute("aria-expanded", "false");
      field.removeAttribute("aria-activedescendant");
      active = -1;
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", place);
    }
    function onScroll(e) { if (e.target !== list) place(); }
    function pick(i) {
      var n = shown[i];
      if (n == null) return;
      var p = parts();
      field.value = multi ? (p.before ? p.before.replace(/\s*$/, " ") : "") + n + ", " : n;
      close();
      field.focus();
      var end = field.value.length;
      try { field.setSelectionRange(end, end); } catch (err) { /* not a text field */ }
    }
    field.addEventListener("input", function () {
      var p = parts();
      // after a comma in a field of several names, every name not used yet; otherwise only once something is typed
      if (p.query || (multi && p.before)) open(); else close();
    });
    field.addEventListener("blur", close);
    field.addEventListener("keydown", function (e) {
      var k = e.key;
      if (!isOpen()) {
        if (k === "ArrowDown") { e.preventDefault(); open(!parts().query); if (isOpen() && !e.altKey) setActive(0); }
        return;
      }
      if (k === "ArrowDown") { e.preventDefault(); setActive(Math.min(active + 1, shown.length - 1)); }
      else if (k === "ArrowUp") { e.preventDefault(); if (e.altKey) { close(); return; } setActive(active - 1); }
      else if (k === "PageDown") { e.preventDefault(); setActive(Math.min(active + 8, shown.length - 1)); }
      else if (k === "PageUp") { e.preventDefault(); setActive(Math.max(active - 8, 0)); }
      else if (k === "Enter") { if (active >= 0) { e.preventDefault(); e.stopPropagation(); pick(active); } else close(); }
      else if (k === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
      else if (k === "Tab") close();
    });
  }

  /* 3. Date fields. With a mouse or trackpad, a date field shows its date as "3 Nov 2026" and opens a month
        calendar in the Vaundro style; the real field, now hidden, still sends 2026-11-03. Arrows move by a day or
        a week, Page Up and Page Down by a month, Enter picks, Escape closes. On touch screens the phone's own date
        wheel is better, so the field stays as it is there. */
  var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  var DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function iso(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }
  function fromIso(s) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s || "");
    if (!m) return null;
    var d = new Date(+m[1], +m[2] - 1, +m[3]);
    return d.getMonth() === +m[2] - 1 ? d : null;
  }
  function show(d) { return d ? d.getDate() + " " + MONTHS[d.getMonth()].slice(0, 3) + " " + d.getFullYear() : ""; }
  function sameDay(a, b) { return a && b && a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate(); }
  // What people type: 2026-11-03, 3 Nov 2026, 3 November 2026, Nov 3 2026, Nov 3, 2026. Never 3/11 or 11/3,
  // which mean different days in different countries.
  function parse(s) {
    s = (s || "").trim().replace(/,/g, " ").replace(/\s+/g, " ");
    if (!s) return "";
    var d = fromIso(s.replace(/\//g, "-")), m;
    if (d) return d;
    var mon = function (w) {
      w = w.toLowerCase().replace(/\.$/, "");
      for (var i = 0; i < 12; i++) if (w.length >= 3 && MONTHS[i].toLowerCase().indexOf(w) === 0) return i;
      return w === "sept" ? 8 : -1;
    };
    var make = function (y, mo, day) {
      if (mo < 0) return null;
      var x = new Date(+y, mo, +day);
      return x.getMonth() === mo && x.getDate() === +day ? x : null;
    };
    if ((m = /^(\d{1,2}) ([A-Za-z.]+) (\d{4})$/.exec(s))) return make(m[3], mon(m[2]), m[1]);
    if ((m = /^([A-Za-z.]+) (\d{1,2}) (\d{4})$/.exec(s))) return make(m[3], mon(m[1]), m[2]);
    return null;
  }

  var cal = null, calFor = null;
  function calendar() {
    if (cal) return cal;
    cal = document.createElement("div");
    cal.className = "vd-cal";
    cal.id = "vd-cal";
    cal.setAttribute("role", "dialog");
    cal.setAttribute("aria-label", "Choose a date");
    cal.hidden = true;
    var head = '<div class="vd-cal-head"><button type="button" class="vd-cal-nav" data-step="-1" aria-label="Previous month"><span aria-hidden="true">&lsaquo;</span></button>' +
      '<h2 class="vd-cal-month" aria-live="polite"></h2>' +
      '<button type="button" class="vd-cal-nav" data-step="1" aria-label="Next month"><span aria-hidden="true">&rsaquo;</span></button></div>';
    var th = DAYS.map(function (d) { return '<th scope="col" abbr="' + d + '">' + d.slice(0, 2) + "</th>"; }).join("");
    cal.innerHTML = head + '<table class="vd-cal-grid" role="grid"><thead><tr>' + th + "</tr></thead><tbody></tbody></table>" +
      '<div class="vd-cal-foot"><button type="button" class="link vd-cal-today">Today</button><button type="button" class="link vd-cal-clear">Clear</button></div>';
    cal.addEventListener("mousedown", function (e) { if (!e.target.closest("button")) e.preventDefault(); });
    document.body.appendChild(cal);
    return cal;
  }
  function dateField(input) {
    if (input.dataset.vdDate) return;
    input.dataset.vdDate = "1";
    var name = labelText(input);
    var wrap = document.createElement("span");
    wrap.className = "vd-date";
    var text = document.createElement("input");
    text.type = "text";
    text.className = "vd-date-text";
    text.autocomplete = "off";
    text.spellcheck = false;
    text.placeholder = "e.g. " + show(new Date());
    if (name) text.setAttribute("aria-label", name);
    if (input.required) text.required = true;
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "vd-date-btn";
    btn.setAttribute("aria-haspopup", "dialog");
    btn.setAttribute("aria-expanded", "false");
    btn.setAttribute("aria-label", "Choose " + (name ? name.toLowerCase() : "a date") + " from a calendar");
    btn.innerHTML = '<span class="vd-date-icon" aria-hidden="true"></span>';
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(text);
    wrap.appendChild(btn);
    wrap.appendChild(input);
    input.type = "hidden";  // sends YYYY-MM-DD as before
    text.value = show(fromIso(input.value));
    var view = null, focusDay = null;

    function set(d) {
      input.value = d ? iso(d) : "";
      text.value = show(d);
      text.setCustomValidity("");
      text.removeAttribute("aria-invalid");
      input.dispatchEvent(new Event("change", { bubbles: true }));
    }
    function readText() {
      var d = parse(text.value);
      if (d === null) {
        text.setCustomValidity("Write the date like " + show(new Date()) + ", or pick it from the calendar.");
        return false;
      }
      set(d || null);
      return true;
    }
    text.addEventListener("change", readText);
    text.addEventListener("input", function () { text.setCustomValidity(""); });
    text.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown" && e.altKey || e.key === "ArrowDown" && !text.value) { e.preventDefault(); openCal(); }
    });
    if (input.form) input.form.addEventListener("reset", function () { setTimeout(function () { text.value = show(fromIso(input.value)); text.setCustomValidity(""); }, 0); });

    function isOpen() { return cal && !cal.hidden && calFor === input; }
    function render() {
      var c = calendar(), chosen = fromIso(input.value), today = new Date();
      c.querySelector(".vd-cal-month").textContent = MONTHS[view.getMonth()] + " " + view.getFullYear();
      var first = new Date(view.getFullYear(), view.getMonth(), 1), lead = (first.getDay() + 6) % 7;
      var day = new Date(first); day.setDate(1 - lead);
      var rows = "";
      for (var w = 0; w < 6; w++) {
        if (w > 3 && day.getMonth() !== view.getMonth()) break;
        rows += "<tr>";
        for (var i = 0; i < 7; i++, day.setDate(day.getDate() + 1)) {
          var out = day.getMonth() !== view.getMonth();
          var cls = (out ? " out" : "") + (sameDay(day, today) ? " today" : "");
          rows += '<td role="gridcell"' + (sameDay(day, chosen) ? ' aria-selected="true"' : "") + '><button type="button" tabindex="-1" class="vd-cal-day' + cls +
            '" data-d="' + iso(day) + '" aria-label="' + DAYS[(day.getDay() + 6) % 7] + " " + day.getDate() + " " + MONTHS[day.getMonth()] + " " + day.getFullYear() +
            (sameDay(day, today) ? ", today" : "") + '">' + day.getDate() + "</button></td>";
        }
        rows += "</tr>";
      }
      c.querySelector("tbody").innerHTML = rows;
      var f = c.querySelector('[data-d="' + iso(focusDay) + '"]');
      if (f) f.tabIndex = 0;
      c.querySelector(".vd-cal-clear").hidden = !input.value;
    }
    function moveTo(d, focus) {
      focusDay = d;
      if (d.getMonth() !== view.getMonth() || d.getFullYear() !== view.getFullYear()) view = new Date(d.getFullYear(), d.getMonth(), 1);
      render();
      if (focus !== false) { var b = cal.querySelector('[data-d="' + iso(d) + '"]'); if (b) b.focus(); }
      place();
    }
    function place() {
      if (!isOpen()) return;
      if (!placeUnder(cal, wrap, false)) closeCal(false);
    }
    function openCal() {
      if (isOpen()) return;
      if (calFor && calFor !== input && cal && !cal.hidden && cal.vdClose) cal.vdClose(false);
      readText();
      var c = calendar();
      calFor = input;
      c.vdClose = closeCal;
      c.vdKey = onKey;
      c.vdClick = onClick;
      var d = fromIso(input.value) || new Date();
      view = new Date(d.getFullYear(), d.getMonth(), 1);
      c.hidden = false;
      c.setAttribute("aria-label", "Choose " + (name ? name.toLowerCase() : "a date"));
      btn.setAttribute("aria-expanded", "true");
      btn.setAttribute("aria-controls", "vd-cal");
      moveTo(d);
      window.addEventListener("scroll", onScroll, true);
      window.addEventListener("resize", place);
      document.addEventListener("pointerdown", outside, true);
    }
    function closeCal(refocus) {
      if (!isOpen()) return;
      cal.hidden = true;
      calFor = null;
      btn.setAttribute("aria-expanded", "false");
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", place);
      document.removeEventListener("pointerdown", outside, true);
      if (refocus) btn.focus();
    }
    function onScroll(e) { if (!cal.contains(e.target)) place(); }
    function outside(e) { if (!cal.contains(e.target) && !wrap.contains(e.target)) closeCal(false); }
    function onKey(e) {
      var k = e.key, d = new Date(focusDay);
      if (k === "Escape") { e.preventDefault(); e.stopPropagation(); closeCal(true); return; }
      if (k === "Tab") {  // Tab stays inside the calendar while it is open
        var f = [].filter.call(cal.querySelectorAll("button"), function (b) { return !b.hidden && (b.tabIndex >= 0); });
        var i = f.indexOf(document.activeElement);
        e.preventDefault();
        f[(i + (e.shiftKey ? -1 : 1) + f.length) % f.length].focus();
        return;
      }
      if (!e.target.classList.contains("vd-cal-day")) return;
      if (k === "ArrowLeft") d.setDate(d.getDate() - 1);
      else if (k === "ArrowRight") d.setDate(d.getDate() + 1);
      else if (k === "ArrowUp") d.setDate(d.getDate() - 7);
      else if (k === "ArrowDown") d.setDate(d.getDate() + 7);
      else if (k === "Home") d.setDate(d.getDate() - (d.getDay() + 6) % 7);
      else if (k === "End") d.setDate(d.getDate() + 6 - (d.getDay() + 6) % 7);
      else if (k === "PageUp" || k === "PageDown") {
        var step = (k === "PageUp" ? -1 : 1) * (e.shiftKey ? 12 : 1), want = d.getDate();
        d = new Date(d.getFullYear(), d.getMonth() + step, 1);
        d.setDate(Math.min(want, new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate()));
      } else if (k === "Enter" || k === " ") { e.preventDefault(); choose(fromIso(e.target.dataset.d)); return; }
      else return;
      e.preventDefault();
      moveTo(d);
    }
    function onClick(e) {
      var b = e.target.closest("button");
      if (!b) return;
      if (b.dataset.d) choose(fromIso(b.dataset.d));
      else if (b.dataset.step) {
        var want = focusDay.getDate(), d = new Date(view.getFullYear(), view.getMonth() + +b.dataset.step, 1);
        d.setDate(Math.min(want, new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate()));
        moveTo(d, false);
      } else if (b.classList.contains("vd-cal-today")) choose(new Date());
      else if (b.classList.contains("vd-cal-clear")) { set(null); closeCal(false); text.focus(); }
    }
    function choose(d) { set(d); closeCal(false); text.focus(); }
    btn.addEventListener("click", function () { if (isOpen()) closeCal(true); else openCal(); });
  }
  function calEvents() {
    var c = calendar();
    if (c.dataset.wired) return;
    c.dataset.wired = "1";
    c.addEventListener("keydown", function (e) { if (c.vdKey) c.vdKey(e); });
    c.addEventListener("click", function (e) { if (c.vdClick) c.vdClick(e); });
  }

  document.querySelectorAll("input[list], input[data-suggest]").forEach(function (f) {
    var l = document.getElementById(f.getAttribute("list") || f.dataset.suggest);
    if (l && l.tagName === "DATALIST" && l.id === "taglist") suggest(f);
  });
  window.vaundroSuggest = suggest;
  if (window.matchMedia && window.matchMedia("(pointer: fine)").matches) {
    var dates = document.querySelectorAll('input[type="date"]:not([data-native])');
    if (dates.length) { calEvents(); dates.forEach(dateField); }
  }
})();
