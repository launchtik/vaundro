// "Copy with source": puts a quote, who said it and a link to the passage on the clipboard.
// The button carries the text (data-copy) and the passage's address in the app (data-link); the address is made
// absolute from this page's, so a pasted link opens on whichever Vaundro the reader is using.
(function () {
  function fallback(text) {
    var t = document.createElement("textarea");
    t.value = text;
    t.setAttribute("readonly", "");
    t.style.position = "fixed";
    t.style.opacity = "0";
    document.body.appendChild(t);
    t.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    document.body.removeChild(t);
    return ok ? Promise.resolve() : Promise.reject();
  }
  function say(btn, words) {
    var was = btn.dataset.label || btn.textContent;
    btn.dataset.label = was;
    btn.textContent = words;
    btn.classList.remove("copied");
    void btn.offsetWidth;  // start the blur-in and pulse again on a second click (theme.css, "Confirmations")
    btn.classList.add("copied");
    clearTimeout(btn._copyTimer);
    btn._copyTimer = setTimeout(function () { btn.textContent = was; btn.classList.remove("copied"); }, 1800);
  }
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-copy]");
    if (!btn) return;
    e.preventDefault();
    var text = btn.dataset.copy;
    if (btn.dataset.link) text += "\n" + new URL(btn.dataset.link, location.href).href;
    var done = navigator.clipboard && window.isSecureContext
      ? navigator.clipboard.writeText(text).catch(function () { return fallback(text); })
      : fallback(text);
    done.then(function () { say(btn, "Copied"); }, function () { say(btn, "Couldn't copy"); });
  });
})();
