/* Scroll motion for the landing page: soft reveals, counting figures, a frosted header and a timeline
   that fills as you scroll. Everything is skipped when the visitor prefers reduced motion. */
(function () {
  "use strict";
  var reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var revealables = document.querySelectorAll(".reveal, .grow-x, .grow-y");

  function countUp(root) {
    if (reduce) return;
    root.querySelectorAll("[data-count]").forEach(function (el) {
      var target = parseFloat(el.dataset.count), suffix = el.dataset.suffix || "", start = null;
      var decimals = (el.dataset.count.split(".")[1] || "").length;
      function frame(t) {
        start = start || t;
        var p = Math.min((t - start) / 1200, 1), eased = 1 - Math.pow(1 - p, 4);
        el.textContent = (target * eased).toLocaleString(undefined, { minimumFractionDigits: decimals, maximumFractionDigits: decimals }) + suffix;
        if (p < 1) requestAnimationFrame(frame);
      }
      requestAnimationFrame(frame);
    });
  }

  if (reduce || !("IntersectionObserver" in window)) {
    revealables.forEach(function (el) { el.classList.add("is-in"); });
  } else {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        e.target.classList.add("is-in");
        countUp(e.target);
        io.unobserve(e.target);
      });
    }, { threshold: 0.15, rootMargin: "0px 0px -6% 0px" });
    revealables.forEach(function (el) { io.observe(el); });
  }

  var header = document.querySelector("[data-scroll-header]");
  var drift = document.querySelector("[data-drift]");
  var steps = document.querySelector("[data-steps]");
  var rail = steps && steps.querySelector("[data-rail]");
  var items = steps ? steps.querySelectorAll("[data-step]") : [];
  var ticking = false;

  function onScroll() {
    ticking = false;
    var y = window.scrollY;
    if (header) header.classList.toggle("is-scrolled", y > 8);
    if (drift && !reduce && window.innerWidth >= 1024) drift.style.transform = "translateY(" + (-y * 0.06) + "px)";
    if (steps && rail) {
      var box = steps.getBoundingClientRect(), mid = window.innerHeight * 0.62;
      var p = reduce ? 1 : Math.max(0, Math.min(1, (mid - box.top) / box.height));
      rail.style.transform = "scaleY(" + p + ")";
      items.forEach(function (it) { it.classList.toggle("is-lit", reduce || it.getBoundingClientRect().top + 20 < mid); });
    }
  }
  window.addEventListener("scroll", function () {
    if (!ticking) { ticking = true; requestAnimationFrame(onScroll); }
  }, { passive: true });
  onScroll();
})();
