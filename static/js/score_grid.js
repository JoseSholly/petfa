/* Score sheet: live totals & grades, keyboard flow, card mode and unsaved-change warning. */
(function () {
  "use strict";
  var form = document.getElementById("score-form");
  if (!form) return;
  var container = document.getElementById("score-grid-container");
  var rows = Array.prototype.slice.call(form.querySelectorAll("tr[data-row]"));
  var inputs = Array.prototype.slice.call(form.querySelectorAll(".score-input"));
  var bands = JSON.parse(document.getElementById("grading-scale").textContent);
  var gradeClass = { A: "grade-good", B: "grade-good", C: "grade-mid", D: "grade-mid", E: "grade-low", F: "grade-low" };
  var dirty = false, current = 0;
  var status = document.getElementById("dirty-status");

  function gradeFor(total) {
    for (var i = 0; i < bands.length; i++) if (total >= bands[i][0]) return bands[i][1];
    return bands[bands.length - 1][1];
  }

  function validate(input) {
    var raw = input.value.trim();
    var max = parseFloat(input.dataset.max);
    var v = parseFloat(raw);
    var bad = raw !== "" && (isNaN(v) || v < 0 || v > max);
    input.classList.toggle("is-invalid", bad);
    input.setAttribute("aria-invalid", bad ? "true" : "false");
    input.title = bad ? "Must be between 0 and " + max : "";
    return bad ? null : (raw === "" ? undefined : v);
  }

  function updateRow(row) {
    var sum = 0, any = false;
    row.querySelectorAll(".score-input").forEach(function (input) {
      var v = validate(input);
      if (typeof v === "number") { sum += v; any = true; }
    });
    var totalEl = row.querySelector("[data-total]");
    var gradeEl = row.querySelector("[data-grade]");
    if (!any) {
      totalEl.textContent = "—"; gradeEl.textContent = "—"; gradeEl.className = "grade grade-none";
      return;
    }
    var rounded = Math.round(sum * 100) / 100;
    var g = gradeFor(rounded);
    totalEl.textContent = rounded;
    gradeEl.textContent = g;
    gradeEl.className = "grade " + (gradeClass[g] || "grade-none");
  }

  rows.forEach(updateRow);

  form.addEventListener("input", function (e) {
    if (!e.target.classList.contains("score-input")) return;
    updateRow(e.target.closest("tr"));
    if (!dirty) { dirty = true; status.textContent = "Unsaved changes"; status.classList.add("text-danger", "fw-semibold"); }
  });

  // Enter moves to the next score box instead of submitting the form.
  form.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" || !e.target.classList.contains("score-input")) return;
    e.preventDefault();
    var i = inputs.indexOf(e.target);
    var next = inputs[e.shiftKey ? i - 1 : i + 1];
    if (next) {
      var row = next.closest("tr");
      if (container.classList.contains("grid-mode-cards") && rows.indexOf(row) !== current) show(rows.indexOf(row));
      next.focus(); next.select();
    }
  });

  window.addEventListener("beforeunload", function (e) {
    if (dirty) { e.preventDefault(); e.returnValue = form.dataset.dirtyWarning; }
  });
  form.addEventListener("submit", function () { dirty = false; });

  // ----- One-student-at-a-time mode -----
  var position = document.getElementById("card-position");
  function show(i) {
    current = Math.max(0, Math.min(i, rows.length - 1));
    rows.forEach(function (r, idx) { r.classList.toggle("is-current", idx === current); });
    position.textContent = "Student " + (current + 1) + " of " + rows.length;
  }
  function setMode(mode) {
    container.classList.toggle("grid-mode-cards", mode === "cards");
    form.querySelectorAll("[data-grid-mode]").forEach(function (b) {
      var on = b.dataset.gridMode === mode;
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.classList.toggle("active", on);
    });
    try { localStorage.setItem("petfa-grid-mode", mode); } catch (err) { /* storage unavailable */ }
    if (mode === "cards") show(current);
  }
  form.querySelectorAll("[data-grid-mode]").forEach(function (b) {
    b.addEventListener("click", function () { setMode(b.dataset.gridMode); });
  });
  form.querySelectorAll("[data-card-step]").forEach(function (b) {
    b.addEventListener("click", function () {
      show(current + parseInt(b.dataset.cardStep, 10));
      var first = rows[current].querySelector(".score-input");
      if (first) first.focus();
    });
  });

  // Jump to a row with an error when its link in the error summary is used.
  document.querySelectorAll("#form-errors a[href^='#']").forEach(function (a) {
    a.addEventListener("click", function () {
      var target = document.getElementById(a.getAttribute("href").slice(1));
      if (target && container.classList.contains("grid-mode-cards")) show(rows.indexOf(target.closest("tr")));
    });
  });

  var saved = null;
  try { saved = localStorage.getItem("petfa-grid-mode"); } catch (err) { saved = null; }
  setMode(saved || (window.matchMedia("(max-width: 575.98px)").matches ? "cards" : "table"));
  var firstError = form.querySelector(".score-input.is-invalid");
  if (firstError) show(rows.indexOf(firstError.closest("tr")));
})();
