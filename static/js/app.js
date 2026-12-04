/* Shared UI behaviour. Keep this file small; the server validates everything again. */
(function () {
  "use strict";

  // Stop number inputs changing value when the page is scrolled over them.
  document.addEventListener("wheel", function (e) {
    if (document.activeElement && document.activeElement.type === "number" && document.activeElement === e.target) {
      document.activeElement.blur();
    }
  }, { passive: true });

  // Ctrl/⌘+K focuses the global search (the hint shows the right key for the platform).
  var isMac = /Mac|iPhone|iPad/.test(navigator.platform || "");
  var hint = document.querySelector("[data-kbd-hint]");
  if (hint && !isMac) hint.textContent = "Ctrl K";
  document.addEventListener("keydown", function (e) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      var box = document.getElementById("global-search");
      if (box) { e.preventDefault(); box.focus(); box.select(); }
    }
  });

  // Close the global search results with Escape or when clicking elsewhere.
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      var r = document.getElementById("search-results");
      if (r) r.innerHTML = "";
    }
  });
  document.addEventListener("click", function (e) {
    var r = document.getElementById("search-results");
    if (r && !e.target.closest(".topbar-search")) r.innerHTML = "";
  });

  // Open the calendar when a date field is clicked anywhere, not just on its icon.
  // Delegated so it also covers fields swapped in by HTMX. Typing still works via keyboard.
  document.addEventListener("click", function (e) {
    var el = e.target;
    if (el instanceof HTMLInputElement && el.type === "date" && !el.disabled && !el.readOnly &&
        typeof el.showPicker === "function") {
      try { el.showPicker(); } catch (err) { /* unsupported or blocked: fall back to native behaviour */ }
    }
  });

  // Confirmation dialogs for destructive actions: <form data-confirm="Are you sure?">
  document.addEventListener("submit", function (e) {
    var msg = e.target.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) e.preventDefault();
  });

  // Move focus to the error summary when a form comes back with errors.
  var summary = document.getElementById("form-errors");
  if (summary) summary.focus();

  // Content swapped in by HTMX (search results, dependent selects, partial lists) fades in softly
  // instead of popping. Skipped for reduced motion and for elements marked data-no-fade.
  var calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  document.body.addEventListener("htmx:afterSwap", function (e) {
    var el = e.detail && e.detail.target;
    if (calm || !el || !el.animate || el.closest("[data-no-fade]")) return;
    el.animate([{ opacity: 0, transform: "translateY(4px)" }, { opacity: 1, transform: "none" }],
      { duration: 220, easing: "cubic-bezier(0.16, 1, 0.3, 1)" });
  });

  // Escape closes the mobile navigation drawer.
  var drawer = document.getElementById("nav-drawer");
  if (drawer) {
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && drawer.checked) drawer.checked = false;
    });
  }
})();
