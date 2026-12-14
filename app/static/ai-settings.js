/* AI settings: show only the fields that the chosen provider uses. Without this script every field
   shows, with its label saying which provider it is for, and the server ignores the ones that don't apply. */
(function () {
  "use strict";
  document.querySelectorAll("form.ai-settings").forEach(function (form) {
    var select = form.querySelector("[data-ai-provider]");
    if (!select) return;
    function update() {
      form.querySelectorAll("[data-ai-for]").forEach(function (el) {
        el.hidden = el.getAttribute("data-ai-for").split(" ").indexOf(select.value) < 0;
      });
    }
    select.addEventListener("change", update);
    update();
  });
})();
