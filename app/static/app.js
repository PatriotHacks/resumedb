/* Small progressive enhancements. Every page works without this script. */
(function () {
  "use strict";

  /* ---- Sidebar: menu button expands/collapses it (touch + keyboard) ---- */
  var sidebar = document.getElementById("sidebar");
  var toggle = document.querySelector("[data-sidebar-toggle]");
  if (sidebar && toggle) {
    function setOpen(open) {
      sidebar.classList.toggle("is-open", open);
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    }
    toggle.addEventListener("click", function () {
      setOpen(!sidebar.classList.contains("is-open"));
    });
    // Close on Escape, or when tapping/clicking outside the sidebar.
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && sidebar.classList.contains("is-open")) {
        setOpen(false);
        toggle.focus();
      }
    });
    document.addEventListener("pointerdown", function (e) {
      if (sidebar.classList.contains("is-open") && !sidebar.contains(e.target)) setOpen(false);
    });
  }

  /* ---- Drag-and-drop file areas ----
     The real <input type=file> covers the drop area (invisible), so clicking,
     tapping, keyboard (Enter/Space) and native drag-and-drop all work. This
     only adds the "drag over" highlight and shows the chosen file name. */
  function formatSize(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return Math.round(bytes / 1024) + " KB";
    return (bytes / (1024 * 1024)).toFixed(1) + " MB";
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-dropzone]"), function (zone) {
    var input = zone.querySelector("input[type=file]");
    var out = zone.querySelector("[data-dropzone-file]");
    if (!input) return;
    var depth = 0;
    zone.addEventListener("dragenter", function () { depth++; zone.classList.add("is-dragover"); });
    zone.addEventListener("dragleave", function () {
      depth = Math.max(0, depth - 1);
      if (!depth) zone.classList.remove("is-dragover");
    });
    zone.addEventListener("drop", function () { depth = 0; zone.classList.remove("is-dragover"); });
    function show() {
      var f = input.files && input.files[0];
      zone.classList.toggle("has-file", !!f);
      if (out) out.textContent = f ? "Selected: " + f.name + " (" + formatSize(f.size) + ")" : "";
    }
    input.addEventListener("change", show);
    show();
  });
})();
