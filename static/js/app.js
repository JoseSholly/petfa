/* Shared UI behaviour. Keep this file small; the server validates everything again. */
(function () {
  "use strict";

  // Stop number inputs changing value when the page is scrolled over them.
  document.addEventListener("wheel", function (e) {
    if (document.activeElement && document.activeElement.type === "number" && document.activeElement === e.target) {
      document.activeElement.blur();
    }
  }, { passive: true });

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

  // Confirmation dialogs for destructive actions: <form data-confirm="Are you sure?">
  document.addEventListener("submit", function (e) {
    var msg = e.target.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) e.preventDefault();
  });

  // Move focus to the error summary when a form comes back with errors.
  var summary = document.getElementById("form-errors");
  if (summary) summary.focus();

  // Auto-dismiss success messages after a few seconds (errors stay).
  document.querySelectorAll(".toast-stack .alert-success, .toast-stack .alert-info").forEach(function (el) {
    setTimeout(function () {
      if (window.bootstrap) bootstrap.Alert.getOrCreateInstance(el).close();
    }, 6000);
  });
})();
