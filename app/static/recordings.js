// Project page: keeps the progress of recordings being transcribed up to date, and reloads the page
// when one finishes or fails (so the new transcript, or the reason, shows). Without JavaScript the
// page still shows where each recording was when it loaded.
(function () {
  "use strict";
  var list = document.getElementById("recordings");
  if (!list) return;
  var url = list.getAttribute("data-poll");
  var STAGES = {load: "Getting the speech model ready", speech: "Finding speech", speakers: "Telling speakers apart",
                words: "Writing down the words", save: "Saving the transcript"};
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
          var j = byId[li.getAttribute("data-job")];
          if (!j || j.status === "failed" || j.status === "done") { reload = true; return; }
          li.className = "job job-" + j.status;
          var state = li.querySelector(".job-state"), bar = li.querySelector("progress");
          if (state) state.textContent = j.status === "running"
            ? (STAGES[j.stage] || "Starting") + " · " + Math.round(j.progress * 100) + "%"
            : (j.status === "uploading" ? "Uploading" : "Waiting for its turn");
          if (bar) bar.value = j.progress;
          var stage = j.status === "running" ? (STAGES[j.stage] || "Starting") : j.status;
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
