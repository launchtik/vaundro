// Project page: keeps the progress of recordings being transcribed up to date, and reloads the page
// when one finishes or fails (so the new transcript, or the reason, shows). Without JavaScript the
// page still shows where each recording was when it loaded.
(function () {
  "use strict";
  var list = document.getElementById("recordings");
  if (!list) return;
  var url = list.getAttribute("data-poll");
  var delay = 3000;
  // Screen readers hear when a recording moves to its next stage, not every percent.
  var said = document.getElementById("recordings-said"), lastStage = {};

  function active() {
    return list.querySelector(".job-uploading, .job-queued, .job-running") !== null;
  }

  function tick() {
    if (!active() || document.hidden) { schedule(); return; }
    fetch(url, {credentials: "same-origin", headers: {"Accept": "application/json"}})
      .then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
      .then(function (data) {
        var byId = {};
        data.jobs.forEach(function (j) { byId[j.id] = j; });
        var reload = false;
        list.querySelectorAll("li[data-job]").forEach(function (li) {
          // A failed recording stays listed until it is dismissed; it is not news on every poll
          // (that reloaded the page every 3 seconds while another recording was being transcribed).
          if (li.classList.contains("job-failed") || li.classList.contains("job-held")) return;
          var j = byId[li.getAttribute("data-job")];
          if (!j || j.status === "failed" || j.status === "held" || j.status === "done") { reload = true; return; }
          li.className = "job job-" + j.status;
          var state = li.querySelector(".job-state"), bar = li.querySelector("progress");
          // A first-time model download has no share of the bar: say what is happening, with a moving bar.
          var sized = !(j.status === "running" && j.stage === "download");
          if (state) state.textContent = j.status === "running"
            ? (j.stage_text || "Starting") + (sized ? " · " + Math.round(j.progress * 100) + "%" : "")
            : (j.status === "uploading" ? "Uploading" : "Waiting for its turn");
          if (bar) { if (sized) bar.value = j.progress; else bar.removeAttribute("value"); }
          var stage = j.status === "running" ? (j.stage_text || "Starting") : j.status;
          var id = li.getAttribute("data-job"), title = li.querySelector(".job-title");
          if (said && lastStage[id] !== undefined && lastStage[id] !== stage && j.status === "running")
            said.textContent = (title ? title.textContent + ": " : "") + stage;
          lastStage[id] = stage;
        });
        if (reload) { location.reload(); return; }
        delay = 3000;
        schedule();
      })
      .catch(function () { delay = Math.min(delay * 2, 60000); schedule(); });
  }

  function schedule() { if (active()) setTimeout(tick, delay); }
  document.addEventListener("visibilitychange", function () { if (!document.hidden) tick(); });
  schedule();
})();
