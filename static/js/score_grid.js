/* Score sheet: live totals & grades, find-a-student filter, save-on-change, keyboard flow and card mode.
   Each finished box (on leaving it or pressing Enter) posts the whole sheet in the background
   (X-Autosave: 1). The server validates every cell again and saves all or nothing, so a bad cell
   blocks the save until it's fixed. The Save button saves anything pending in the same way. */
(function () {
  "use strict";
  var form = document.getElementById("score-form");
  if (!form) return;
  var container = document.getElementById("score-grid-container");
  var rows = Array.prototype.slice.call(form.querySelectorAll("tr[data-row]"));
  var inputs = Array.prototype.slice.call(form.querySelectorAll(".score-input"));
  var bands = JSON.parse(document.getElementById("grading-scale").textContent);
  var gradeClass = { A: "grade-good", B: "grade-good", C: "grade-mid", D: "grade-mid", E: "grade-low", F: "grade-low" };
  var current = rows[0] || null;

  function gradeFor(total) {
    for (var i = 0; i < bands.length; i++) if (total >= bands[i][0]) return bands[i][1];
    return bands[bands.length - 1][1];
  }

  function validate(input) {
    var raw = input.value.trim();
    var max = parseFloat(input.dataset.max);
    var v = parseFloat(raw);
    var bad = raw !== "" && (isNaN(v) || v < 0 || v > max);
    input.classList.toggle("input-error", bad);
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

  // ----- Save on change -----
  var status = document.getElementById("dirty-status");
  var statusText = status.querySelector("[data-save-text]");
  var statusIcon = status.querySelector("[data-save-icon]");
  var edits = 0, savedEdits = 0, timer = null, inFlight = false, again = false;
  var saveButton = form.querySelector('button[type="submit"]');

  function setStatus(kind, text) {
    statusText.textContent = text;
    status.classList.toggle("text-error", kind === "error");
    status.classList.toggle("font-semibold", kind === "error");
    status.classList.toggle("text-muted", kind !== "error");
    statusIcon.className = "bi " + ({ saving: "bi-arrow-repeat animate-spin", saved: "bi-cloud-check", error: "bi-exclamation-triangle", pending: "bi-pencil" }[kind] || "bi-cloud-check");
  }
  function isDirty() { return edits !== savedEdits; }
  function clockTime() { return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }

  function showServerErrors(errors) {
    var first = null;
    Object.keys(errors).forEach(function (name) {
      var input = form.elements[name];
      if (!input || !input.classList) return;
      input.classList.add("input-error");
      input.setAttribute("aria-invalid", "true");
      var slot = input.parentElement.querySelector("[data-cell-error]");
      if (slot) { slot.textContent = errors[name][0]; slot.hidden = false; }
      first = first || input;
    });
    return first;
  }

  function save(keepalive) {
    clearTimeout(timer);
    if (!isDirty()) return;
    if (form.querySelector(".score-input.input-error")) {
      setStatus("error", "Not saved: fix the highlighted score.");
      return;
    }
    if (inFlight) { again = true; return; }
    inFlight = true;
    var sending = edits;
    setStatus("saving", "Saving…");
    fetch(form.action || window.location.href, {
      method: "POST",
      body: new FormData(form),
      headers: { "X-Autosave": "1", "Accept": "application/json" },
      credentials: "same-origin",
      keepalive: !!keepalive
    }).then(function (response) {
      return response.json().then(function (data) { return { ok: response.ok, data: data }; });
    }).then(function (result) {
      if (result.ok) {
        savedEdits = sending;
        setStatus(isDirty() ? "pending" : "saved", isDirty() ? "Unsaved changes" : "All changes saved · " + clockTime());
      } else {
        showServerErrors(result.data.errors || {});
        setStatus("error", "Not saved: fix the highlighted score.");
      }
    }).catch(function () {
      setStatus("error", "Couldn't reach the server. Retrying…");
      timer = setTimeout(save, 5000);
    }).then(function () {
      inFlight = false;
      if (again) { again = false; save(); }
    });
  }

  form.addEventListener("input", function (e) {
    if (!e.target.classList.contains("score-input")) return;
    var slot = e.target.parentElement.querySelector("[data-cell-error]");
    if (slot) slot.hidden = true;
    updateRow(e.target.closest("tr"));
    edits++;
    setStatus("pending", "Unsaved changes");
  });
  // A finished box (left, or Enter pressed) saves straight away; there is no typing delay.
  form.addEventListener("change", function (e) {
    if (e.target.classList.contains("score-input")) save();
  });
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "hidden" && isDirty()) save(true);
  });
  window.addEventListener("beforeunload", function (e) {
    if (isDirty()) { e.preventDefault(); e.returnValue = form.dataset.dirtyWarning; }
  });
  // The Save button saves in place; with nothing pending it just confirms everything is saved.
  form.addEventListener("submit", function (e) {
    e.preventDefault();
    if (isDirty()) { save(); return; }
    setStatus("saved", inFlight ? "Saving…" : "All changes are saved · " + clockTime());
    if (saveButton) saveButton.blur();
  });

  // ----- Find a student -----
  var filter = document.getElementById("student-filter");
  var noMatch = document.getElementById("no-match");
  var filterStatus = document.getElementById("filter-status");
  function visibleRows() { return rows.filter(function (r) { return !r.hidden; }); }
  function applyFilter() {
    var term = filter.value.trim().toLowerCase();
    rows.forEach(function (r) { r.hidden = !!term && r.dataset.name.indexOf(term) === -1; });
    var shown = visibleRows();
    noMatch.hidden = shown.length > 0 || !term;
    noMatch.querySelector("[data-filter-text]").textContent = filter.value.trim();
    filterStatus.textContent = term ? shown.length + " of " + rows.length + " students shown" : "";
    if (isCards()) show(shown.indexOf(current) === -1 ? shown[0] : current);
  }
  if (filter) {
    filter.addEventListener("input", applyFilter);
    filter.addEventListener("keydown", function (e) {
      if (e.key === "Enter") { // jump into the first match instead of submitting the form
        e.preventDefault();
        var row = visibleRows()[0];
        var first = row && row.querySelector(".score-input");
        if (first) { if (isCards()) show(row); first.focus(); first.select(); }
      } else if (e.key === "Escape" && filter.value) {
        filter.value = ""; applyFilter();
      }
    });
  }

  // Enter moves to the next visible score box instead of submitting the form.
  form.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" || !e.target.classList.contains("score-input")) return;
    e.preventDefault();
    var open = inputs.filter(function (i) { return !i.closest("tr").hidden; });
    var idx = open.indexOf(e.target);
    var next = open[e.shiftKey ? idx - 1 : idx + 1];
    if (next) {
      var row = next.closest("tr");
      if (isCards() && row !== current) show(row);
      next.focus(); next.select();
    }
  });

  // ----- One-student-at-a-time mode -----
  var position = document.getElementById("card-position");
  function isCards() { return container.classList.contains("grid-mode-cards"); }
  function show(row) {
    var pool = visibleRows();
    if (!pool.length) { position.textContent = "No students shown"; return; }
    current = row && pool.indexOf(row) !== -1 ? row : pool[0];
    rows.forEach(function (r) { r.classList.toggle("is-current", r === current); });
    position.textContent = "Student " + (pool.indexOf(current) + 1) + " of " + pool.length;
  }
  function setMode(mode) {
    container.classList.toggle("grid-mode-cards", mode === "cards");
    form.querySelectorAll("[data-grid-mode]").forEach(function (b) {
      b.setAttribute("aria-pressed", b.dataset.gridMode === mode ? "true" : "false");
    });
    try { localStorage.setItem("petfa-grid-mode", mode); } catch (err) { /* storage unavailable */ }
    if (mode === "cards") show(current);
  }
  form.querySelectorAll("[data-grid-mode]").forEach(function (b) {
    b.addEventListener("click", function () { setMode(b.dataset.gridMode); });
  });
  form.querySelectorAll("[data-card-step]").forEach(function (b) {
    b.addEventListener("click", function () {
      var pool = visibleRows();
      var i = Math.max(0, Math.min(pool.indexOf(current) + parseInt(b.dataset.cardStep, 10), pool.length - 1));
      show(pool[i]);
      var first = current && current.querySelector(".score-input");
      if (first) first.focus();
    });
  });

  // Jump to a row with an error when its link in the error summary is used.
  document.querySelectorAll("#form-errors a[href^='#']").forEach(function (a) {
    a.addEventListener("click", function () {
      var target = document.getElementById(a.getAttribute("href").slice(1));
      if (target && isCards()) show(target.closest("tr"));
    });
  });

  var savedMode = null;
  try { savedMode = localStorage.getItem("petfa-grid-mode"); } catch (err) { savedMode = null; }
  setMode(savedMode || (window.matchMedia("(max-width: 575.98px)").matches ? "cards" : "table"));
  var firstError = form.querySelector(".score-input.input-error");
  if (firstError) show(firstError.closest("tr"));
})();
