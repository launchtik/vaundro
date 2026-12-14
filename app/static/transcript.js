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
  tags.forEach(t => {
    const c = document.createElement("span");
    c.className = "chip"; c.textContent = t.name; c.dataset.id = t.id;
    c.addEventListener("click", () => c.classList.toggle("on"));
    pick.appendChild(c);
  });

  function close() { pop.hidden = true; sel = null; range = null; }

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
  document.addEventListener("keydown", e => { if (e.key === "Escape") close(); });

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
