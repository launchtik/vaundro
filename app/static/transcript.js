// Turn a text selection in the transcript into a highlight.
// The transcript's text nodes add up to exactly the stored body, so the
// character offset of a selection point is the length of the text before it.
// The browser counts text in UTF-16 units (an emoji is two), the server in characters (an emoji is one),
// so offsets are worked out in UTF-16 here and changed to characters only when the highlight is sent.
(function () {
  const body = document.getElementById("body");
  const pop = document.getElementById("popover");
  if (!body || !pop) return;
  const tags = JSON.parse(document.getElementById("tags-data").textContent || "[]");
  const project = body.dataset.project, transcript = body.dataset.transcript;
  let sel = null;

  function offsetOf(node, off) {
    const r = document.createRange();
    r.setStart(body, 0);
    r.setEnd(node, off);
    return r.toString().length;
  }
  // Characters (Unicode code points, as the server counts them) in the first n UTF-16 units of text.
  const chars = (text, n) => [...text.slice(0, n)].length;
  const low = c => c >= 0xdc00 && c <= 0xdfff;  // second half of an emoji or other character outside the BMP

  const pick = pop.querySelector(".pick");
  // Existing tags are toggle buttons, so they work from the keyboard and say whether they are on.
  if (tags.length) { pick.setAttribute("role", "group"); pick.setAttribute("aria-label", "Tags"); }
  tags.forEach(t => {
    const c = document.createElement("button");
    c.type = "button"; c.className = "chip"; c.textContent = t.name; c.dataset.id = t.id;
    c.setAttribute("aria-pressed", "false");
    c.addEventListener("click", () => c.setAttribute("aria-pressed", String(c.classList.toggle("on"))));
    pick.appendChild(c);
  });
  // Many tags: a field above them narrows the list as you type. Tags already picked stay in view.
  let filterTags = null;
  if (tags.length > 12) {
    const filter = document.createElement("input");
    filter.type = "search"; filter.className = "pick-filter"; filter.placeholder = "Filter tags";
    filter.autocomplete = "off"; filter.setAttribute("aria-label", "Filter tags");
    const none = document.createElement("p");
    none.className = "pick-none small muted"; none.hidden = true; none.setAttribute("aria-live", "polite");
    pick.before(filter); pick.after(none);
    filterTags = () => {
      const q = filter.value.trim().toLowerCase();
      let shown = 0;
      pick.querySelectorAll(".chip").forEach(c => {
        c.hidden = !(!q || c.textContent.toLowerCase().includes(q) || c.classList.contains("on"));
        if (!c.hidden) shown++;
      });
      none.hidden = shown > 0;
      none.textContent = shown ? "" : "No tag has that name. Add it as a new tag below.";
    };
    filter.addEventListener("input", filterTags);
    // Enter goes to the first tag left, ready to pick with Space; it never saves the highlight.
    filter.addEventListener("keydown", e => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      const first = pick.querySelector(".chip:not([hidden])");
      if (first) first.focus();
    });
    filterTags.reset = () => { if (filter.value) { filter.value = ""; filterTags(); } };
  }

  // Where focus was before the popover opened, to go back there when it closes.
  let returnTo = null;
  function close() {
    if (pop.hidden) return;
    pop.hidden = true; sel = null; range = null; hiddenFocus = null; pop.style.visibility = "";
    if (returnTo && document.contains(returnTo)) returnTo.focus({ preventScroll: true });
    returnTo = null;
  }

  // Several places match typed words: the popover says which one it shows and moves between them.
  const nav = pop.querySelector(".match-nav"), count = nav && nav.querySelector(".match-count");
  let found = null;   // { words, hits, i } from the last typed search
  let fromTyped = false;

  function onSelect(keepFocus) {
    setTimeout(() => {
      const s = window.getSelection();
      if (!s || s.isCollapsed || !s.rangeCount) return;
      const r = s.getRangeAt(0);
      if (!body.contains(r.startContainer) || !body.contains(r.endContainer)) return;
      let start = offsetOf(r.startContainer, r.startOffset), end = offsetOf(r.endContainer, r.endOffset);
      // Snap to whole words, so a drag that clips a word still saves the word.
      const text = body.textContent, word = /[\p{L}\p{N}'’-]/u;
      while (start > 0 && word.test(text[start - 1]) && word.test(text[start])) start--;
      while (end < text.length && word.test(text[end]) && word.test(text[end - 1])) end++;
      while (start < end && /\s/.test(text[start])) start++;
      while (end > start && /\s/.test(text[end - 1])) end--;
      // Never cut a character in half.
      if (start > 0 && low(text.charCodeAt(start))) start--;
      if (end < text.length && low(text.charCodeAt(end))) end++;
      if (end - start < 2) return;
      const typedNow = fromTyped; fromTyped = false;
      if (nav) {
        nav.hidden = !(typedNow && found && found.hits.length > 1);
        if (!nav.hidden) count.textContent = `${found.i + 1} of ${found.hits.length}`;
      }
      sel = { start, end };
      pop.querySelector(".quote").textContent = "“" + text.slice(start, end).slice(0, 240) + "”";
      pop.querySelector(".error").hidden = true;
      range = r.cloneRange();
      if (pop.hidden) { returnTo = document.activeElement; if (filterTags) filterTags.reset(); }
      pop.hidden = false;
      place();
      // On touch screens the keyboard would open over the text, so focus only with a mouse or keyboard.
      if (keepFocus !== true && !window.matchMedia("(pointer: coarse)").matches) pop.querySelector(".new-tags").focus({ preventScroll: true });
    }, 0);
  }
  // Keep the popover next to the selected text, never on top of it: below it, or above it when the
  // space below is too small, and moved along when the transcript or page scrolls. It never covers the
  // sticky header: it slides under it like the text does, and it is out of sight while its words are
  // scrolled out of view, coming back when they return.
  let range = null, hiddenFocus = null;
  function view() {
    // The part of the window the transcript text shows in: below sticky bars, inside the transcript panel when it scrolls.
    let top = 0, bottom = window.innerHeight;
    document.querySelectorAll(".top, .view-switch").forEach(el => {
      const cs = getComputedStyle(el), b = el.getBoundingClientRect();
      if ((cs.position === "sticky" || cs.position === "fixed") && cs.display !== "none" && b.top <= 1) top = Math.max(top, b.bottom);
    });
    const page = { top, bottom }, panel = body.closest(".reader");
    if (panel && panel.scrollHeight > panel.clientHeight + 1 && getComputedStyle(panel).overflowY !== "visible") {
      const b = panel.getBoundingClientRect();
      return { page, text: { top: Math.max(top, b.top), bottom: Math.min(bottom, b.bottom) } };
    }
    return { page, text: page };
  }
  function place() {
    if (pop.hidden || !range) return;
    const rect = range.getBoundingClientRect(), h = pop.offsetHeight, w = pop.offsetWidth, gap = 8;
    const { page, text } = view();
    const away = rect.bottom <= text.top || rect.top >= text.bottom;
    if (away) {
      if (pop.contains(document.activeElement)) hiddenFocus = document.activeElement;
      pop.style.visibility = "hidden";
      return;
    }
    const top = Math.max(rect.top, text.top), bottom = Math.min(rect.bottom, text.bottom);
    const above = top - h - gap >= page.top + gap && page.bottom - bottom - gap < h;
    pop.style.top = (window.scrollY + (above ? top - h - gap : bottom + gap)) + "px";
    pop.style.left = (window.scrollX + Math.max(8, Math.min(rect.left, window.innerWidth - w - 8))) + "px";
    if (pop.style.visibility) {
      pop.style.visibility = "";
      if (hiddenFocus && document.contains(hiddenFocus)) hiddenFocus.focus({ preventScroll: true });
      hiddenFocus = null;
    }
  }
  window.addEventListener("scroll", place, { capture: true, passive: true });
  window.addEventListener("resize", place);
  // Mouse, touch and keyboard (shift + arrows) selections all open the popover.
  body.addEventListener("mouseup", () => onSelect());
  body.addEventListener("touchend", () => onSelect());
  body.addEventListener("keyup", e => { if (e.shiftKey) onSelect(); });

  pop.querySelector(".cancel").addEventListener("click", close);
  document.addEventListener("keydown", e => { if (e.key === "Escape" && !pop.hidden) { e.preventDefault(); close(); } });

  // Without a mouse: type words from the transcript, and they are selected as if dragged over.
  // When the words are there more than once, Find again (or Next and Previous in the popover) moves
  // to the next place they are said.
  const typed = document.querySelector(".type-hl-form");
  const at = n => {   // the text node and offset at character n of the body
    const walk = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    let node, seen = 0;
    while ((node = walk.nextNode())) {
      if (n <= seen + node.length) return [node, n - seen];
      seen += node.length;
    }
    return [body, body.childNodes.length];
  };
  function show(i, keepFocus) {
    const n = found.hits.length;
    found.i = ((i % n) + n) % n;
    const hit = found.hits[found.i];
    const r = document.createRange();
    r.setStart(...at(hit.index)); r.setEnd(...at(hit.index + hit[0].length));
    const s = window.getSelection(); s.removeAllRanges(); s.addRange(r);
    // Bring the words a third of the way down the transcript panel (or the page, where the panel doesn't scroll).
    const panel = body.closest(".reader"), at3 = r.getBoundingClientRect().top;
    if (panel && panel.scrollHeight > panel.clientHeight + 1 && getComputedStyle(panel).overflowY !== "visible") {
      const box = panel.getBoundingClientRect();
      panel.scrollTop += at3 - box.top - box.height / 3;
    } else window.scrollBy(0, at3 - window.innerHeight / 3);
    fromTyped = true;
    onSelect(keepFocus);
  }
  if (typed) typed.addEventListener("submit", e => {
    e.preventDefault();
    const input = typed.querySelector("input"), msg = typed.querySelector(".type-hl-msg");
    const words = input.value.trim().split(/\s+/).filter(Boolean);
    if (!words.length) return;
    const key = words.join(" ").toLowerCase();
    if (found && found.key === key && found.hits.length > 1) return show(found.i + 1);
    const esc = w => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/['’‘]/g, "['’‘]").replace(/["“”]/g, "[\"“”]");
    const re = new RegExp(words.map(esc).join("\\s+"), "giu");
    const hits = [...body.textContent.matchAll(re)];
    if (!hits.length) {
      found = null;
      msg.textContent = "Those words are not in this transcript. Check the spelling, or type fewer words.";
      return;
    }
    found = { key, hits, i: 0 };
    msg.textContent = hits.length === 1 ? "" : `Found ${hits.length} times. Press Find again, or use Next in the highlight box, to go to the next one.`;
    show(0);
  });
  if (typed) typed.querySelector("input").addEventListener("input", () => { found = null; typed.querySelector(".type-hl-msg").textContent = ""; });
  if (nav) {
    nav.querySelector(".prev").addEventListener("click", () => { if (found) show(found.i - 1, true); });
    nav.querySelector(".next").addEventListener("click", () => { if (found) show(found.i + 1, true); });
  }

  // Save once: the button is off while the highlight is being saved, so a double click saves one highlight.
  // When saving fails, the popover stays open with the selection, tags and note, and says what to do.
  const save = pop.querySelector(".save"), err = pop.querySelector(".error");
  err.setAttribute("role", "alert");
  function fail(text, link) {
    err.textContent = text;
    if (link) {
      const a = document.createElement("a");
      a.href = link.href; a.textContent = link.text; a.target = "_blank"; a.rel = "noopener";
      err.append(" ", a, link.after || "");
    }
    err.hidden = false;
    save.disabled = false; save.removeAttribute("aria-busy");
  }
  save.addEventListener("click", async () => {
    if (!sel || save.disabled) return;
    const text = body.textContent;
    const payload = {
      start: chars(text, sel.start), end: chars(text, sel.end),
      note: pop.querySelector(".note").value,
      tag_ids: [...pick.querySelectorAll(".chip.on")].map(c => c.dataset.id),
      new_tags: pop.querySelector(".new-tags").value.split(",").map(s => s.trim()).filter(Boolean),
    };
    save.disabled = true; save.setAttribute("aria-busy", "true"); err.hidden = true;
    let res;
    try {
      res = await fetch(`/p/${project}/t/${transcript}/highlights`, {
        method: "POST", headers: { "Content-Type": "application/json", "Accept": "application/json" }, body: JSON.stringify(payload),
      });
    } catch (e) {
      return fail("Could not save: the server could not be reached. Check your connection and press Save highlight again.");
    }
    // Signed out (the session ended or you signed out in another tab): the server answers 401, or sends
    // the request on to the sign-in page.
    if (res.status === 401 || (res.redirected && new URL(res.url).pathname === "/login")) {
      return fail("Could not save: you were signed out.", {
        href: "/login?next=" + encodeURIComponent(location.pathname), text: "Sign in again",
        after: " (opens in a new tab), then press Save highlight again here.",
      });
    }
    const data = await res.json().catch(() => null);
    if (res.ok && data && data.id) {
      location.href = location.pathname + "#h-" + data.id;
      location.reload();
      return;
    }
    const detail = data && typeof data.detail === "string" ? data.detail : "";
    fail("Could not save: " + (detail || "something went wrong (error " + res.status + "). Press Save highlight to try again."));
  });

  // "+ Tag" on a card: open the field ready to type.
  document.querySelectorAll(".add-tag").forEach(d => d.addEventListener("toggle", () => {
    if (d.open) d.querySelector("input").focus();
  }));
})();
