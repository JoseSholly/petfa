/* Live preview of the examination mark while configuring tests. Django re-validates on submit. */
(function () {
  "use strict";
  var form = document.getElementById("scheme-form");
  if (!form) return;
  var total = parseInt(form.dataset.total || "100", 10);
  var countInput = form.querySelector('[data-role="test-count"]');
  var wrappers = form.querySelectorAll("[data-test-wrapper]");
  var examEl = document.getElementById("exam-max");
  var badge = document.getElementById("total-badge");
  var badgeText = document.getElementById("total-text");
  var problems = document.getElementById("scheme-problems");

  function count() {
    var n = parseInt(countInput.value, 10);
    if (isNaN(n)) return 0;
    return Math.max(0, Math.min(n, wrappers.length));
  }

  function update() {
    var n = count(), sum = 0, issues = [];
    wrappers.forEach(function (w, i) {
      var input = w.querySelector("input");
      var visible = i < n;
      w.hidden = !visible;
      input.disabled = !visible;
      if (!visible) return;
      var v = parseInt(input.value, 10);
      if (isNaN(v) || v <= 0) {
        issues.push("Test " + (i + 1) + " needs a mark greater than 0.");
        input.classList.toggle("is-invalid", input.value !== "");
      } else {
        input.classList.remove("is-invalid");
        sum += v;
      }
    });
    if (n < 1) issues.push("Choose at least 1 test.");
    var exam = total - sum;
    if (exam <= 0) issues.push(sum >= total ? "Tests use " + sum + " of " + total + " marks — leave some marks for the examination." : "");
    examEl.textContent = exam > 0 ? exam : "0";
    var ok = issues.filter(Boolean).length === 0;
    badge.className = "badge fs-6 px-3 py-2 " + (ok ? "total-ok" : "total-bad");
    badge.querySelector("i").className = "bi me-1 " + (ok ? "bi-check-circle" : "bi-exclamation-triangle");
    badgeText.textContent = ok ? "Total " + total + " / " + total : "Tests " + sum + " + exam " + Math.max(exam, 0);
    problems.textContent = issues.filter(Boolean).join(" ");
  }

  form.addEventListener("input", update);
  form.addEventListener("change", update);
  form.querySelectorAll("[data-preset]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var values = btn.dataset.preset.split(",");
      countInput.value = values.length;
      wrappers.forEach(function (w, i) { w.querySelector("input").value = values[i] || ""; });
      update();
    });
  });
  // Re-enable hidden inputs just before submit so the server sees a consistent form.
  form.addEventListener("submit", function () {
    wrappers.forEach(function (w) { w.querySelector("input").disabled = false; });
  });
  update();
})();
