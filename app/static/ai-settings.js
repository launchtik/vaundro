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
    // A model name belongs to one provider: switching provider clears a name that came with the page,
    // so a local model's name is never sent to Anthropic (an edited name is left alone).
    var model = form.querySelector("[data-ai-model]");
    var first = select.value, firstModel = model ? model.value : "";
    select.addEventListener("change", function () {
      if (model && model.value === firstModel) model.value = select.value === first ? firstModel : "";
    });
    select.addEventListener("change", update);
    update();
  });
})();
