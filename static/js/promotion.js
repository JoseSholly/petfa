/* Promotion review: bulk set decisions and keep a live count. The server validates again. */
(function () {
  "use strict";
  var form = document.getElementById("promotion-form");
  if (!form) return;
  var summary = document.getElementById("decision-summary");
  var groups = Array.prototype.slice.call(form.querySelectorAll("fieldset.decision"));

  function update() {
    if (!summary) return;
    var promote = 0, repeat = 0, open = 0;
    groups.forEach(function (g) {
      var c = g.querySelector("input:checked");
      if (!c) open++; else if (c.value === "PROMOTE") promote++; else repeat++;
    });
    summary.textContent = promote + " moving up · " + repeat + " repeating" + (open ? " · " + open + " still to decide" : "");
  }
  form.querySelectorAll("[data-set-all]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      groups.forEach(function (g) {
        var value = btn.dataset.setAll === "suggested" ? g.dataset.suggested : btn.dataset.setAll;
        var input = value && g.querySelector('input[value="' + value + '"]');
        if (input) input.checked = true;
      });
      update();
    });
  });
  form.addEventListener("change", update);
  update();
})();
