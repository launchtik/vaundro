/* Drop-down choices in the Vaundro style instead of the system's own menu. Each <select> gets a button that shows
   the chosen option in full and opens a list styled like the Admin menu. The <select> stays in the form, hidden,
   and is what the form sends: picking an option here sets it and fires its "change" event, so scripts that listen
   to the select (ai-settings.js) keep working. Without this script the plain select shows instead.
   Keys follow the usual select-only combobox: Enter, Space or Down opens; arrows, Home, End and typing move;
   Enter picks; Escape or Tab closes. Focus stays on the button the whole time (aria-activedescendant). */
(function () {
  "use strict";
  var n = 0, MARGIN = 8;

  function nameOf(sel) {
    var own = sel.getAttribute("aria-label");
    if (own) return own;
    var lab = sel.labels && sel.labels[0];
    if (!lab) return "";
    var copy = lab.cloneNode(true);
    copy.querySelectorAll("select, button, [hidden]").forEach(function (el) { el.remove(); });
    return copy.textContent.replace(/\s+/g, " ").trim();
  }

  // The top bar stays at the top of the screen on wider screens: a list never opens under it.
  function topLimit() {
    var head = document.querySelector("header.top");
    if (!head) return MARGIN;
    var pos = getComputedStyle(head).position;
    return (pos === "sticky" || pos === "fixed") ? Math.max(MARGIN, head.getBoundingClientRect().bottom + 4) : MARGIN;
  }

  function enhance(sel) {
    if (sel.dataset.vdSelect) return;
    sel.dataset.vdSelect = "1";
    var id = "vd-select-" + (++n);
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "vd-select-btn";
    btn.id = id + "-btn";
    btn.setAttribute("role", "combobox");
    btn.setAttribute("aria-haspopup", "listbox");
    btn.setAttribute("aria-expanded", "false");
    btn.setAttribute("aria-controls", id + "-list");
    var label = nameOf(sel);
    if (label) btn.setAttribute("aria-label", label);
    var text = document.createElement("span");
    text.className = "vd-select-text";
    btn.appendChild(text);

    var list = document.createElement("ul");
    list.className = "vd-select-list";
    list.id = id + "-list";
    list.setAttribute("role", "listbox");
    if (label) list.setAttribute("aria-label", label);
    list.hidden = true;
    list.addEventListener("mousedown", function (e) { e.preventDefault(); });  // keep focus on the button
    // The select stays in the form (and is what is sent), but out of sight and out of the tab order.
    sel.classList.add("vd-select-native");
    sel.setAttribute("tabindex", "-1");
    sel.setAttribute("aria-hidden", "true");
    sel.parentNode.insertBefore(btn, sel.nextSibling);
    document.body.appendChild(list);

    var active = -1, typed = "", typedAt = 0;

    function options() { return Array.prototype.slice.call(sel.options); }
    function sync() {
      var o = sel.options[sel.selectedIndex];
      text.textContent = o ? o.textContent.trim() : "";
      btn.disabled = sel.disabled;
      if (btn.disabled) close();
    }
    function build() {
      list.textContent = "";
      options().forEach(function (o, i) {
        var li = document.createElement("li");
        li.id = id + "-opt-" + i;
        li.setAttribute("role", "option");
        li.textContent = o.textContent.trim();
        li.setAttribute("aria-selected", i === sel.selectedIndex ? "true" : "false");
        if (o.disabled) li.setAttribute("aria-disabled", "true");
        li.addEventListener("click", function () { if (!o.disabled) { pick(i); close(); } });
        li.addEventListener("mousemove", function () { if (active !== i) setActive(i, false); });
        list.appendChild(li);
      });
    }
    function setActive(i, scroll) {
      var items = list.children;
      if (active >= 0 && items[active]) items[active].classList.remove("active");
      active = i;
      if (i < 0 || !items[i]) { btn.removeAttribute("aria-activedescendant"); return; }
      items[i].classList.add("active");
      btn.setAttribute("aria-activedescendant", items[i].id);
      if (scroll !== false) {
        var top = items[i].offsetTop, bottom = top + items[i].offsetHeight;
        if (top < list.scrollTop) list.scrollTop = top;
        else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight;
      }
    }
    function move(from, step) {
      var opts = options(), i = from;
      for (var k = 0; k < opts.length; k++) {
        i += step;
        if (i < 0 || i >= opts.length) return from;
        if (!opts[i].disabled) return i;
      }
      return from;
    }
    function pick(i) {
      if (i < 0 || i === sel.selectedIndex) return;
      sel.selectedIndex = i;
      sync();
      sel.dispatchEvent(new Event("input", { bubbles: true }));
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    }
    function isOpen() { return !list.hidden; }
    function place() {
      var r = btn.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = window.innerHeight;
      var limit = topLimit();
      // the button went under the top bar or off the screen: the list goes with it
      if (r.bottom < limit || r.top > vh) { close(); return; }
      list.style.fontSize = getComputedStyle(btn).fontSize;
      list.style.minWidth = Math.min(r.width, vw - 2 * MARGIN) + "px";
      // as wide as the button, or wider for long options, up to 30rem; a longer option wraps
      var rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
      list.style.maxWidth = Math.min(vw - 2 * MARGIN, Math.max(r.width, 30 * rem)) + "px";
      var want = Math.min(list.scrollHeight + 2, vh * 0.6);
      var below = vh - r.bottom - MARGIN, above = r.top - limit - 4;
      var up = below < want && above > below;
      var h = Math.max(Math.min(want, up ? above : below), 0);
      list.style.maxHeight = h + "px";
      list.style.top = (up ? r.top - 4 - h : r.bottom + 4) + "px";
      var w = list.offsetWidth;
      list.style.left = Math.max(MARGIN, Math.min(r.left, vw - MARGIN - w)) + "px";
      list.classList.toggle("up", up);
    }
    function open(at) {
      if (btn.disabled || isOpen()) return;
      build();
      list.hidden = false;
      btn.setAttribute("aria-expanded", "true");
      place();
      setActive(at == null ? (sel.selectedIndex >= 0 ? sel.selectedIndex : move(-1, 1)) : at);
      window.addEventListener("scroll", onScroll, true);
      window.addEventListener("resize", place);
      document.addEventListener("pointerdown", outside, true);
    }
    function close() {
      if (!isOpen()) return;
      list.hidden = true;
      btn.setAttribute("aria-expanded", "false");
      btn.removeAttribute("aria-activedescendant");
      active = -1;
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", place);
      document.removeEventListener("pointerdown", outside, true);
    }
    function onScroll(e) { if (e.target !== list) place(); }  // the list's own scrolling moves nothing
    function outside(e) { if (!btn.contains(e.target) && !list.contains(e.target)) close(); }
    function typeAhead(ch) {
      var now = Date.now();
      typed = (now - typedAt > 700 ? "" : typed) + ch.toLowerCase();
      typedAt = now;
      var opts = options(), start = isOpen() ? active : sel.selectedIndex;
      // the same letter again steps through the options that start with it
      var same = typed.split("").every(function (c) { return c === typed[0]; });
      var q = same ? typed[0] : typed, from = same || typed.length === 1 ? start + 1 : start;
      for (var k = 0; k < opts.length; k++) {
        var i = (Math.max(from, 0) + k) % opts.length;
        if (!opts[i].disabled && opts[i].textContent.trim().toLowerCase().indexOf(q) === 0) return i;
      }
      return -1;
    }

    btn.addEventListener("click", function () { if (isOpen()) close(); else open(); });
    btn.addEventListener("blur", close);
    btn.addEventListener("keydown", function (e) {
      var k = e.key, last = sel.options.length - 1;
      if (Date.now() - typedAt > 700) typed = "";
      if (!isOpen()) {
        if (k === "Enter" || k === " " || k === "ArrowDown" || k === "ArrowUp") { e.preventDefault(); open(); }
        else if (k === "Home") { e.preventDefault(); open(move(-1, 1)); }
        else if (k === "End") { e.preventDefault(); open(move(last + 1, -1)); }
        else if (k.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey && k !== " ") {
          var hit = typeAhead(k);
          open(hit >= 0 ? hit : undefined);
        }
        return;
      }
      if (k === "ArrowDown") { e.preventDefault(); if (e.altKey) return; setActive(move(active, 1)); }
      else if (k === "ArrowUp") { e.preventDefault(); if (e.altKey) { pick(active); close(); return; } setActive(move(active, -1)); }
      else if (k === "Home") { e.preventDefault(); setActive(move(-1, 1)); }
      else if (k === "End") { e.preventDefault(); setActive(move(last + 1, -1)); }
      else if (k === "PageDown") { e.preventDefault(); setActive(Math.min(move(active + 9, 1), last)); }
      else if (k === "PageUp") { e.preventDefault(); setActive(Math.max(move(active - 9, -1), 0)); }
      else if (k === "Enter" || (k === " " && !typed)) { e.preventDefault(); pick(active); close(); }
      else if (k === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
      else if (k === "Tab") { close(); }
      else if (k.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        var hit = typeAhead(k);
        if (hit >= 0) setActive(hit);
      }
    });
    // A click on the select's <label> focuses the hidden select: hand that focus to the button.
    sel.addEventListener("focus", function () { if (!btn.disabled) btn.focus(); });
    // Changes made by other scripts, or a form reset, show on the button too.
    sel.addEventListener("change", sync);
    if (sel.form) sel.form.addEventListener("reset", function () { setTimeout(sync, 0); });
    if (window.MutationObserver) {
      new MutationObserver(function () { sync(); if (isOpen()) { build(); setActive(sel.selectedIndex); place(); } })
        .observe(sel, { attributes: true, attributeFilter: ["disabled"], childList: true, subtree: true });
    }
    sync();
  }

  window.vaundroSelect = enhance;
  document.querySelectorAll("select:not([multiple]):not([size]):not([data-native])").forEach(enhance);
})();
