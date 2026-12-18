/* Keyboard shortcuts (the list is app/shortcuts.py; base.html renders it into the sheet that ? opens).
   Single keys and "g then a key", never with Ctrl, Alt or Cmd, so the browser's and screen readers' own keys stay
   theirs. Nothing happens while focus is in a field, a menu, a list box or an open dialog, or when another script
   already handled the key. People can turn the single-key shortcuts off in the sheet (WCAG 2.1.4); the sheet itself
   always opens from "Keyboard shortcuts" in the sidebar, so that is where they come back on. */
(function () {
  "use strict";
  var OFF = "vaundro-shortcuts-off";
  var sheet = document.getElementById("kb-sheet");
  var note = document.querySelector(".kb-note");
  function get() { try { return localStorage.getItem(OFF) === "1"; } catch (e) { return false; } }
  function set(off) { try { if (off) localStorage.setItem(OFF, "1"); else localStorage.removeItem(OFF); } catch (e) { /* storage off */ } }

  // The on/off switch, in the sheet and on the Help page.
  document.querySelectorAll("[data-kb-switch]").forEach(function (box) {
    box.closest(".kb-switch").hidden = false;
    box.checked = !get();
    box.addEventListener("change", function () {
      set(!box.checked);
      document.querySelectorAll("[data-kb-switch]").forEach(function (b) { b.checked = box.checked; });
      say(box.checked ? "Shortcuts are on." : "Shortcuts are off. Turn them on again from Keyboard shortcuts in the menu.");
    });
  });

  var timer = null;
  function say(text) {
    if (!note) return;
    note.textContent = text;
    note.classList.add("on");
    clearTimeout(timer);
    timer = setTimeout(function () { note.classList.remove("on"); note.textContent = ""; }, 3200);
  }

  function openSheet(from) {
    if (!sheet || typeof sheet.showModal !== "function") { location.href = "/help#shortcuts"; return; }
    if (sheet.open) return;
    var back = from || document.activeElement;
    sheet.addEventListener("close", function onClose() {
      sheet.removeEventListener("close", onClose);
      // The close event comes a moment after Escape; a key pressed meanwhile may already have moved focus.
      var a = document.activeElement;
      if (a && a !== document.body && !sheet.contains(a)) return;
      if (back && back.isConnected && back.focus) back.focus({ preventScroll: true });
    });
    sheet.showModal();
    sheet.querySelector(".kb-sheet-x").focus();
  }
  if (sheet) sheet.addEventListener("click", function (e) { if (e.target === sheet) sheet.close(); });
  document.querySelectorAll("[data-kb-open]").forEach(function (a) {
    a.addEventListener("click", function (e) {
      if (!sheet || typeof sheet.showModal !== "function" || location.pathname === "/help") return;  // the link goes to Help
      e.preventDefault();
      // On narrow screens the sidebar slides over the page; close it first so focus comes back somewhere visible.
      var close = document.querySelector(".side-close");
      if (close && document.documentElement.classList.contains("side-open")) close.click();
      openSheet(a);
    });
  });

  // Where a key must never act: anything you type into or pick from, and anything a dialog or menu owns.
  var TYPING = "input, textarea, select, [contenteditable]:not([contenteditable=false]), " +
    "[role=textbox], [role=combobox], [role=listbox], [role=option], [role=menu], [role=menuitem], [role=grid], " +
    "[role=slider], [role=spinbutton], [role=tablist], [role=tab], [role=radiogroup], [role=application]";
  function busy(e) {
    var el = e.target;
    if (el && el.closest && el.closest(TYPING)) return true;
    if (document.querySelector("dialog[open]")) return true;
    var pop = document.getElementById("popover");   // the new-highlight box on an interview
    if (pop && !pop.hidden) return true;
    if (document.querySelector(".vd-cal:not([hidden]), .vd-select-list:not([hidden])")) return true;
    return false;
  }
  function visible(el) { return !!(el && el.getClientRects().length && getComputedStyle(el).visibility !== "hidden"); }

  // j / k: lists of highlights, interviews and search results.
  var ITEMS = ".hl-list .hl-card, .hl-grid .hl-card, table.rows-link tbody tr, ol.matches > li";
  var chosen = null;
  function items() { return [].filter.call(document.querySelectorAll(ITEMS), visible); }
  function choose(el) {
    if (chosen) chosen.classList.remove("kb-on");
    var interview = el.closest(".hl-list");
    if (interview) document.querySelectorAll(".hl-card.focus").forEach(function (c) { c.classList.remove("focus"); });
    chosen = el;
    el.classList.add("kb-on");
    if (interview) el.classList.add("focus");
    if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "-1");
    // Phones show one side of an interview at a time: the highlights side, where the card is.
    var sw = document.querySelector('.view-switch:not([hidden]) button[data-view="highlights"]');
    if (interview && sw && sw.getAttribute("aria-pressed") !== "true" && !visible(el)) sw.click();
    el.focus({ preventScroll: true });
    var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    el.scrollIntoView({ block: "nearest", behavior: still ? "auto" : "smooth" });
  }
  function current() {
    if (chosen && chosen.isConnected && visible(chosen)) return chosen;
    var a = document.activeElement;
    return a && a.closest ? a.closest(ITEMS) : null;
  }
  function step(by) {
    var list = items();
    if (!list.length) return false;
    var at = list.indexOf(current());
    var next = at < 0 ? (by > 0 ? 0 : list.length - 1) : Math.max(0, Math.min(list.length - 1, at + by));
    choose(list[next]);
    return true;
  }
  function openItem() {
    var it = current();
    if (!it) { if (items().length) say("Choose an item first with j or k."); return !!items().length; }
    var quote = it.closest(".hl-list") && it.querySelector("blockquote");
    if (quote) { quote.click(); return true; }   // on an interview: show the passage in the transcript
    var link = it.querySelector("[data-kb-open-item]") || it.querySelector('a[href*="/t/"]') || it.querySelector("a[href]");
    if (link) { link.click(); return true; }
    return false;
  }

  function search() {
    var box = document.querySelector("header.top form.search input[name=q]");
    if (!box || !visible(box)) box = document.querySelector("main input[name=q]");
    if (!box || !visible(box)) return false;
    box.focus();
    box.select();
    return true;
  }
  function go(sel) {
    var a = document.querySelector(sel);
    if (!a) return false;
    location.href = a.href;
    return true;
  }
  var GO = {
    i: 'nav.side a[href="/inbox"]',
    w: "nav.side .side-ws-name",
    p: "header.top .crumbs a[href^='/p/']",
  };
  function goTo(k) {
    if (k === "h") {
      var ws = document.querySelector("nav.side .side-ws-name");
      if (!ws) return false;
      location.href = ws.getAttribute("href") + "/highlights";
      return true;
    }
    return GO[k] ? go(GO[k]) : false;
  }

  function newHighlight() {
    var d = document.querySelector("details.type-hl");
    if (!d) return false;
    var sw = document.querySelector('.view-switch:not([hidden]) button[data-view="transcript"]');
    if (sw && sw.getAttribute("aria-pressed") !== "true") sw.click();
    d.open = true;
    var input = d.querySelector("input");
    input.focus();
    d.scrollIntoView({ block: "nearest" });
    return true;
  }
  function tag() {
    if (!document.querySelector(".hl-list .hl-card")) return false;
    var card = current();
    card = card && card.closest(".hl-list .hl-card");
    if (!card) {
      var marked = document.querySelectorAll(".hl-list .hl-card.focus");
      card = marked.length === 1 ? marked[0] : null;
    }
    if (!card) { say("Choose a highlight first with j or k."); return true; }
    var add = card.querySelector("details.add-tag");
    if (!add) return false;
    add.open = true;   // transcript.js focuses its field when it opens
    var f = add.querySelector("input");
    if (f) f.focus();
    return true;
  }

  var pending = null, pendingTimer = null;
  document.addEventListener("keydown", function (e) {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.isComposing || e.repeat) return;
    if (busy(e)) { pending = null; return; }
    var k = e.key;
    if (get()) return;   // turned off: the sheet still opens from Keyboard shortcuts in the menu
    if (k === "?") { e.preventDefault(); openSheet(); return; }
    if (pending === "g") {
      pending = null; clearTimeout(pendingTimer);
      if (goTo(k)) e.preventDefault();
      return;
    }
    if (e.shiftKey && k !== "?") return;
    var done = false;
    switch (k) {
      case "/": done = search(); break;
      case "g": pending = "g"; pendingTimer = setTimeout(function () { pending = null; }, 1500); done = true; break;
      case "j": done = step(1); break;
      case "k": done = step(-1); break;
      case "o": done = openItem(); break;
      case "h": done = newHighlight(); break;
      case "t": done = tag(); break;
      case "n": done = go("a[data-kb-next]"); break;
      case "p": done = go("a[data-kb-prev]"); break;
    }
    if (done) e.preventDefault();
  });
})();
