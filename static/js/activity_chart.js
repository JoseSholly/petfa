/* Dashboard activity chart: hover/focus tooltip and line/bar toggle. Data comes from the server. */
(function () {
  "use strict";
  var fig = document.getElementById("activity-chart");
  if (!fig) return;
  var svg = fig.querySelector("svg");
  var points = JSON.parse(document.getElementById("activity-points").textContent); // [label, value, x, y, prior]
  var priorEl = fig.querySelector("[data-tip-prior]");
  var tip = fig.querySelector(".chart-tooltip");
  var dot = fig.querySelector(".chart-dot");
  var cursor = fig.querySelector(".chart-cursor");
  var vb = svg.viewBox.baseVal;

  function place(i) {
    var p = points[i];
    if (!p) return;
    var box = svg.getBoundingClientRect(), host = fig.getBoundingClientRect();
    var px = box.left - host.left + (p[2] / vb.width) * box.width;
    var py = box.top - host.top + (p[3] / vb.height) * box.height;
    dot.style.left = px + "px"; dot.style.top = py + "px";
    cursor.setAttribute("x1", p[2]); cursor.setAttribute("x2", p[2]);
    tip.querySelector("[data-tip-label]").textContent = p[0];
    tip.querySelector("[data-tip-value]").textContent = p[1].toLocaleString();
    if (priorEl) priorEl.textContent = p[4].toLocaleString();
    var left = Math.min(Math.max(px - tip.offsetWidth - 16, 8), host.width - tip.offsetWidth - 8);
    tip.style.left = left + "px";
    tip.style.top = Math.max(py - tip.offsetHeight / 2, 8) + "px";
  }
  function nearest(clientX) {
    var box = svg.getBoundingClientRect();
    var x = ((clientX - box.left) / box.width) * vb.width;
    var best = 0;
    points.forEach(function (p, i) { if (Math.abs(p[2] - x) < Math.abs(points[best][2] - x)) best = i; });
    return best;
  }
  svg.addEventListener("pointermove", function (e) { cursor.setAttribute("visibility", "visible"); place(nearest(e.clientX)); });
  svg.addEventListener("pointerleave", function () { cursor.setAttribute("visibility", "hidden"); place(points.length - 1); });
  window.addEventListener("resize", function () { place(points.length - 1); });
  place(points.length - 1);

  document.querySelectorAll("[data-chart-mode]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      fig.dataset.mode = btn.dataset.chartMode;
      document.querySelectorAll("[data-chart-mode]").forEach(function (b) {
        var on = b === btn;
        b.setAttribute("aria-pressed", on ? "true" : "false");
      });
      dot.hidden = fig.dataset.mode === "bar";
    });
  });
})();
