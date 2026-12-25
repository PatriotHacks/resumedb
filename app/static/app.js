/* Small progressive enhancements. Every page works without this script. */
(function () {
  "use strict";

  /* ---- Selects that submit their form when changed (role switcher) ---- */
  Array.prototype.forEach.call(document.querySelectorAll("[data-autosubmit]"), function (sel) {
    sel.addEventListener("change", function () { sel.form.submit(); });
  });

  /* ---- Compare form: send the picks in the order they were ticked ----
     A form sends checkboxes in page order. Earlier picks come first, in the order the server knows. */
  var compareForm = document.getElementById("compare-form");
  if (compareForm) {
    var order = compareForm.getAttribute("data-picked").split(" ");
    document.addEventListener("change", function (e) {
      if (e.target.name !== "compare") return;
      order = order.filter(function (id) { return id !== e.target.value; });
      if (e.target.checked) order.push(e.target.value);
    });
    compareForm.addEventListener("formdata", function (e) {
      var ticked = e.formData.getAll("compare");
      e.formData.delete("compare");
      // Boxes the browser restored without a change event are not in `order`; they go last.
      order.filter(function (id) { return ticked.indexOf(id) >= 0; })
        .concat(ticked.filter(function (id) { return order.indexOf(id) < 0; }))
        .forEach(function (id) { e.formData.append("compare", id); });
    });
  }

  /* ---- Slow forms (job match): show progress and ignore a second submit ---- */
  Array.prototype.forEach.call(document.querySelectorAll("form[data-busy-submit]"), function (form) {
    var status = form.querySelector("[data-busy-status]");
    var button = form.querySelector("button[type=submit]");
    function reset() {
      form.removeAttribute("aria-busy");
      if (button) { button.disabled = false; }
      if (status) { status.hidden = true; }
    }
    form.addEventListener("submit", function (e) {
      if (form.getAttribute("aria-busy") === "true") { e.preventDefault(); return; }   // already running
      form.setAttribute("aria-busy", "true");
      if (button) { button.disabled = true; }
      if (status) { status.hidden = false; }
    });
    window.addEventListener("pageshow", reset);       // back/forward cache restores a busy page
  });

  /* ---- Drag-and-drop file areas ----
     The real <input type=file> covers the drop area (invisible), so clicking,
     tapping, keyboard (Enter/Space) and native drag-and-drop all work. This
     only adds the "drag over" highlight and shows the chosen file name. */
  function formatSize(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return Math.round(bytes / 1024) + " KB";
    return (bytes / (1024 * 1024)).toFixed(1) + " MB";
  }
  /* Bulk upload: one name and email per chosen file, in the same order the browser sends the files.
     Batches over a limit are stopped here so nothing typed is lost; the server checks again.
     What was typed for a file comes back when a file of that name is chosen again, also after the server refused the batch. */
  var typed = Object.create(null);            // a file can be called "constructor"
  function remember(name, person, email) { if (person || email) (typed[name] = typed[name] || []).push([person, email]); }
  function showBatch(input, out) {
    var files = Array.prototype.slice.call(input.files || []);
    var rows = document.querySelector("[data-file-rows]");
    var template = document.querySelector("template[data-file-row]");
    var MB = 1024 * 1024, total = 0, problem = "";
    files.forEach(function (f) {
      total += f.size;
      if (f.size > input.dataset.maxFileMb * MB) problem = f.name + " is over " + input.dataset.maxFileMb + " MB.";
    });
    // Not ">": the server's limit also counts the rest of the form, so a full 50 MB of files never fits.
    if (total >= input.dataset.maxBatchMb * MB) problem = "These files must be under " + input.dataset.maxBatchMb + " MB together.";
    if (files.length > input.dataset.maxFiles) problem = "Please choose at most " + input.dataset.maxFiles + " files.";
    input.setCustomValidity(problem);
    Array.prototype.forEach.call(rows.children, function (row) {
      var fields = row.querySelectorAll("input");
      remember(row.dataset.file, fields[0].value, fields[1].value);
    });
    out.textContent = problem || (files.length ? files.length + (files.length === 1 ? " file" : " files") + " selected (" + formatSize(total) + ")" : "");
    rows.textContent = "";
    if (problem) return;
    files.forEach(function (f, i) {
      var row = template.content.cloneNode(true);
      row.querySelector("legend").textContent = (i + 1) + ". " + f.name;
      row.firstElementChild.dataset.file = f.name;
      var known = (typed[f.name] || []).shift() || ["", ""];
      Array.prototype.forEach.call(row.querySelectorAll("input"), function (field, n) {
        field.id = "file-" + i + "-" + field.name;
        field.value = known[n];
        field.previousElementSibling.htmlFor = field.id;
      });
      rows.appendChild(row);
    });
  }
  var refused = document.querySelector("[data-typed]");
  if (refused) JSON.parse(refused.dataset.typed).forEach(function (t) { remember(t[0], t[1], t[2]); });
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
      if (input.multiple) {
        showBatch(input, out);
        zone.classList.toggle("has-file", !!f && !input.validity.customError);
      }
    }
    input.addEventListener("change", show);
    show();
  });
})();
