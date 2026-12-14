// Turn a text selection in the transcript into a highlight.
// The transcript's text nodes add up to exactly the stored body, so the
// character offset of a selection point is the length of the text before it.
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

  // Where focus was before the popover opened, to go back there when it closes.
  let returnTo = null;
  function close() {
    if (pop.hidden) return;
    pop.hidden = true; sel = null; range = null;
    if (returnTo && document.contains(returnTo)) returnTo.focus({ preventScroll: true });
    returnTo = null;
  }

  function onSelect() {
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
      if (end - start < 2) return;
      sel = { start, end };
      pop.querySelector(".quote").textContent = "“" + text.slice(start, end).slice(0, 240) + "”";
      pop.querySelector(".error").hidden = true;
      range = r.cloneRange();
      if (pop.hidden) returnTo = document.activeElement;
      pop.hidden = false;
      place();
      // On touch screens the keyboard would open over the text, so focus only with a mouse or keyboard.
      if (!window.matchMedia("(pointer: coarse)").matches) pop.querySelector(".new-tags").focus({ preventScroll: true });
    }, 0);
  }
  // Keep the popover next to the selected text, never on top of it: below it, or above it when the
  // space below is too small, and moved along when the transcript or page scrolls.
  let range = null;
  function place() {
    if (pop.hidden || !range) return;
    const rect = range.getBoundingClientRect(), h = pop.offsetHeight, w = pop.offsetWidth, gap = 8;
    const above = rect.top - h - gap >= 8 && window.innerHeight - rect.bottom - gap < h;
    pop.style.top = (window.scrollY + (above ? rect.top - h - gap : rect.bottom + gap)) + "px";
    pop.style.left = (window.scrollX + Math.max(8, Math.min(rect.left, window.innerWidth - w - 8))) + "px";
  }
  window.addEventListener("scroll", place, { capture: true, passive: true });
  window.addEventListener("resize", place);
  // Mouse, touch and keyboard (shift + arrows) selections all open the popover.
  body.addEventListener("mouseup", onSelect);
  body.addEventListener("touchend", onSelect);
  body.addEventListener("keyup", e => { if (e.shiftKey) onSelect(); });

  pop.querySelector(".cancel").addEventListener("click", close);
  document.addEventListener("keydown", e => { if (e.key === "Escape" && !pop.hidden) { e.preventDefault(); close(); } });

  // Without a mouse: type words from the transcript, and they are selected as if dragged over.
  const typed = document.querySelector(".type-hl-form");
  if (typed) typed.addEventListener("submit", e => {
    e.preventDefault();
    const words = typed.querySelector("input").value.trim().split(/\s+/).filter(Boolean);
    const msg = typed.querySelector(".type-hl-msg");
    if (!words.length) return;
    const esc = w => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/['’‘]/g, "['’‘]").replace(/["“”]/g, "[\"“”]");
    const re = new RegExp(words.map(esc).join("\\s+"), "giu");
    const text = body.textContent, hits = [...text.matchAll(re)];
    if (!hits.length) { msg.textContent = "Those words are not in this transcript. Check the spelling, or type fewer words."; return; }
    msg.textContent = hits.length === 1 ? "" : `Found ${hits.length} times; this is the first. Type more words to pick another.`;
    const at = n => {   // the text node and offset at character n of the body
      const walk = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
      let node, seen = 0;
      while ((node = walk.nextNode())) {
        if (n <= seen + node.length) return [node, n - seen];
        seen += node.length;
      }
      return [body, body.childNodes.length];
    };
    const r = document.createRange();
    r.setStart(...at(hits[0].index)); r.setEnd(...at(hits[0].index + hits[0][0].length));
    const s = window.getSelection(); s.removeAllRanges(); s.addRange(r);
    // Bring the words a third of the way down the transcript panel (or the page, where the panel doesn't scroll).
    const panel = body.closest(".reader"), at3 = r.getBoundingClientRect().top;
    if (panel && panel.scrollHeight > panel.clientHeight + 1 && getComputedStyle(panel).overflowY !== "visible") {
      const box = panel.getBoundingClientRect();
      panel.scrollTop += at3 - box.top - box.height / 3;
    } else window.scrollBy(0, at3 - window.innerHeight / 3);
    onSelect();
  });

  pop.querySelector(".save").addEventListener("click", async () => {
    if (!sel) return;
    const payload = {
      start: sel.start, end: sel.end,
      note: pop.querySelector(".note").value,
      tag_ids: [...pick.querySelectorAll(".chip.on")].map(c => c.dataset.id),
      new_tags: pop.querySelector(".new-tags").value.split(",").map(s => s.trim()).filter(Boolean),
    };
    const res = await fetch(`/p/${project}/t/${transcript}/highlights`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
    });
    if (res.ok) {
      const { id } = await res.json();
      location.href = location.pathname + "#h-" + id;
      location.reload();
    } else {
      const err = pop.querySelector(".error");
      err.textContent = "Could not save: " + ((await res.json().catch(() => ({}))).detail || res.status);
      err.hidden = false;
    }
  });

  // "+ Tag" on a card: open the field ready to type.
  document.querySelectorAll(".add-tag").forEach(d => d.addEventListener("toggle", () => {
    if (d.open) d.querySelector("input").focus();
  }));
})();
