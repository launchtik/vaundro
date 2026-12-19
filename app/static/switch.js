// Switches (theme.css "Switches"). A switch alone in a form.switch-form saves as soon as it is flipped: the form
// carries the new value in a hidden field, and asks first when it has data-confirm (cancelling flips it back).
// After the page comes back, the switch that was flipped pulses once so you can see it took.
(function () {
  var KEY = "vaundro:switched";
  document.addEventListener("change", function (e) {
    var sw = e.target;
    if (!sw.matches || !sw.matches("form.switch-form input.switch")) return;
    var form = sw.form;
    var send = function () {
      try { sessionStorage.setItem(KEY, form.getAttribute("action")); } catch (err) { /* no pulse then */ }
      form.dataset.vdConfirmed = "1";
      if (form.requestSubmit) form.requestSubmit(); else form.submit();
    };
    if (form.hasAttribute("data-confirm") && window.vaundroConfirm) {
      window.vaundroConfirm({ title: form.getAttribute("data-confirm"), text: form.getAttribute("data-confirm-text"),
        action: form.getAttribute("data-confirm-action"), from: sw }, function (ok) {
        if (ok) send(); else sw.checked = !sw.checked;
      });
    } else send();
  });
  try {
    var done = sessionStorage.getItem(KEY);
    sessionStorage.removeItem(KEY);
    if (done) document.querySelectorAll("form.switch-form").forEach(function (f) {
      if (f.getAttribute("action") === done) { var s = f.querySelector("input.switch"); if (s) s.classList.add("saved"); }
    });
  } catch (err) { /* storage blocked */ }
})();
