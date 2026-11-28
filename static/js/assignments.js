/* Assignments page: class-teacher switch disables subject picks; live summary. Server re-validates. */
(function () {
  "use strict";
  var form = document.getElementById("assign-form");
  if (!form) return;
  var summary = document.getElementById("assign-summary");
  var rows = Array.prototype.slice.call(form.querySelectorAll(".assign-row"));

  function update() {
    var whole = [], bySubject = [];
    rows.forEach(function (row) {
      var ct = row.querySelector("[data-ct]");
      var fieldset = row.querySelector(".assign-subjects");
      fieldset.disabled = ct.checked;
      var picked = Array.prototype.slice.call(row.querySelectorAll("[data-subject]:checked")).map(function (i) { return i.dataset.subject; });
      var assigned = ct.checked || picked.length > 0;
      row.classList.toggle("is-assigned", assigned);
      if (ct.checked) whole.push(row.dataset.class);
      else if (picked.length) bySubject.push(picked.join(", ") + " in " + row.dataset.class);
    });
    var parts = [];
    if (whole.length) parts.push("Class teacher of " + whole.join(", "));
    if (bySubject.length) parts.push(bySubject.join(" · "));
    summary.textContent = parts.length ? parts.join(" · ") : "Nothing assigned yet: they won't see any pupils.";
    summary.classList.toggle("text-body-secondary", !parts.length);
  }
  form.addEventListener("change", update);
  update();
})();
