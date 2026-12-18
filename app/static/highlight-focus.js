// Interview page: click a highlighted passage in the transcript to bring its highlight card to the middle of the
// screen, or click a card's quote to bring its passage to the middle of the transcript. Loaded for every role
// (transcript.js, which turns selections into highlights, is for editors only).
(function () {
  "use strict";
  const body = document.getElementById("body");
  if (!body) return;
  const motion = () => (window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");

  // The nearest ancestor that scrolls on its own (the transcript panel on wide screens), or null for the page.
  function scroller(el) {
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      if (/(auto|scroll)/.test(getComputedStyle(p).overflowY) && p.scrollHeight > p.clientHeight) return p;
    }
    return null;
  }

  // Scroll only what has to move so `el` sits in the middle of what you can see. A thing taller than the
  // view lines up with the top instead, so its start is never cut off. The sticky header is left out.
  function center(el, behavior) {
    const r = el.getBoundingClientRect(), box = scroller(el);
    if (box) {
      const b = box.getBoundingClientRect();
      box.scrollTo({ top: box.scrollTop + r.top - b.top - Math.max(0, (b.height - r.height) / 2), behavior });
      return;
    }
    const head = document.querySelector("header.top");
    const top = head && getComputedStyle(head).position === "sticky" ? head.getBoundingClientRect().bottom : 0;
    const room = window.innerHeight - top;
    window.scrollTo({ top: window.scrollY + r.top - top - Math.max(16, (room - r.height) / 2), behavior });
  }

  // Phones: one column at a time, with a switch between the transcript and the highlights. Wide screens show
  // both and ignore the switch (the CSS only acts below 861px).
  // After a form on this page was sent, place-head.js takes the #anchor off the address so the page stays put;
  // it is kept here so the right column still shows on phones and the card is still marked.
  const kept = document.documentElement.getAttribute("data-place-hash"), hash = location.hash || kept || "";
  const page = document.querySelector(".interview"), sw = document.querySelector(".view-switch");
  function view(name) {
    if (!page || !sw) return;
    page.classList.toggle("view-transcript", name === "transcript");
    page.classList.toggle("view-highlights", name === "highlights");
    sw.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.view === name)));
  }
  if (sw) {
    sw.hidden = false;
    sw.querySelectorAll("button").forEach(b => b.addEventListener("click", () => {
      view(b.dataset.view);
      if (window.matchMedia("(max-width: 860px)").matches) sw.scrollIntoView({ block: "nearest" });
    }));
    // The highlights side also when the address points into it (#summary, #details) or a notice from a form
    // there is showing (place.js puts it under the button), so the notice and what it is about can be seen.
    const inList = el => !!(el && el.closest(".hl-col") && !el.closest(".t-head, .view-switch"));
    let target = null;
    try { target = hash.length > 1 && document.getElementById(decodeURIComponent(hash.slice(1))); } catch (e) { /* bad address */ }
    view(hash.startsWith("#h-") || inList(target) || inList(document.querySelector(".notice-pop")) ? "highlights" : "transcript");
  }

  const ids = span => span.dataset.h.split(" ");
  const passage = id => [...body.querySelectorAll(".hl")].find(s => ids(s).includes(id));

  function mark(id) {
    document.querySelectorAll(".focus").forEach(e => e.classList.remove("focus"));
    const card = document.getElementById("h-" + id);
    if (card) card.classList.add("focus");
    body.querySelectorAll(".hl").forEach(s => { if (ids(s).includes(id)) s.classList.add("focus"); });
    return card;
  }

  // Passage -> card. Clicking the same overlapping passage again moves on to the next highlight under it.
  body.addEventListener("click", e => {
    const span = e.target.closest(".hl");
    if (!span || !window.getSelection().isCollapsed) return;
    const under = ids(span), now = under.indexOf((document.querySelector(".hl-card.focus") || {}).dataset?.h);
    const id = under[(now + 1) % under.length];
    view("highlights");
    const card = mark(id);
    if (card) center(card, motion());
  });

  // Card -> passage.
  document.querySelectorAll(".hl-card blockquote").forEach(q => q.addEventListener("click", () => {
    if (!window.getSelection().isCollapsed) return;
    const id = q.closest(".hl-card").dataset.h;
    mark(id);
    view("transcript");
    const span = passage(id);
    if (span) center(span, motion());
  }));

  // Arriving from a search result (?at=START-END#found): the matched passage in the middle of the transcript.
  const found = document.getElementById("found");
  if (found && location.hash === "#found") {
    requestAnimationFrame(() => { center(found, "auto"); found.focus({ preventScroll: true }); });
  }

  // A quote an AI answer or summary cited (?cite=…#found): "Show the quote again" brings it back to the middle and
  // lights it up again (the light is a CSS animation, replayed by taking its class off and putting it back).
  const again = document.querySelector(".cite-again");
  if (again && found) again.addEventListener("click", () => {
    view("transcript");
    center(found, motion());
    body.querySelectorAll(".found.cited").forEach(s => { s.classList.remove("cited"); void s.offsetWidth; s.classList.add("cited"); });
    found.focus({ preventScroll: true });
  });

  // A target hidden in a closed <details> (a summary key point, #kp-2) is opened, put in view and focused.
  function reveal(el, behavior) {
    for (let d = el.closest("details:not([open])"); d; d = d.parentElement && d.parentElement.closest("details:not([open])")) d.open = true;
    view(el.closest(".hl-col") ? "highlights" : "transcript");
    if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "-1");
    requestAnimationFrame(() => { center(el, behavior); el.focus({ preventScroll: true }); });
  }
  // "Back to the summary" on the same page: no reload, the key point comes back into view.
  document.querySelectorAll('.cite-back[href^="#"]').forEach(a => a.addEventListener("click", e => {
    const el = document.getElementById(a.getAttribute("href").slice(1));
    if (!el) return;
    e.preventDefault();
    reveal(el, motion());
  }));
  if (/^#kp-\d+$/.test(hash) && !kept) {
    const el = document.getElementById(hash.slice(1));
    if (el) reveal(el, "auto");
  }

  // Arriving with #h-<id> (after saving a highlight, or from a link): the card and its passage both in the middle.
  if (hash.startsWith("#h-")) {
    const id = hash.slice(3), card = mark(id), span = passage(id);
    if (kept) return;  // the page is being kept where the viewer was
    requestAnimationFrame(() => {
      if (span && scroller(span)) center(span, "auto");
      if (card) center(card, "auto");
    });
  }
})();
