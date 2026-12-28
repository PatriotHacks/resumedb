/* Small progressive enhancements. Every page works without this script. */
(function () {
  "use strict";

  /* ---- Selects that submit their form when changed (role switcher) ---- */
  Array.prototype.forEach.call(document.querySelectorAll("[data-autosubmit]"), function (sel) {
    sel.addEventListener("change", function () { sel.form.submit(); });
  });

  /* ---- Comparison tray (library, shortlist) ----
     The slots of the tray hold the picks, in the order ticked. Every change goes into the page's address, its links to
     other library pages and its forms at once, so paging, searching or opening a profile never loses a tick. */
  var tray = document.getElementById("compare-form");
  if (tray) {
    var slots = tray.querySelector(".tray-slots"), status = tray.querySelector(".tray-status");
    var max = Number(tray.dataset.max), hints = JSON.parse(tray.dataset.hints);
    var library = new URL(tray.dataset.library, location.href).pathname;
    var chosen = function () { return Array.prototype.slice.call(slots.querySelectorAll("[data-id]")); };
    var picks = function () { return chosen().map(function (li) { return li.dataset.id; }); };
    var boxes = function () { return Array.prototype.slice.call(document.querySelectorAll("input[type=checkbox][name=compare]")); };
    var withPicks = function (address, ids) {
      var url = new URL(address, location.href);
      url.searchParams.delete("compare");
      ids.forEach(function (id) { url.searchParams.append("compare", id); });
      return url.pathname + url.search + url.hash;
    };
    var carries = function (address) {              // library, shortlists, profiles and the comparison; not job match or admin
      var url = new URL(address, location.href);
      return url.origin === location.origin && url.pathname.indexOf(library) === 0 &&
        /^($|resumes\/|shortlists|compare$)/.test(url.pathname.slice(library.length));
    };
    var show = function (hint) {
      var ids = picks();
      tray.querySelector("[data-count]").textContent = ids.length;
      tray.querySelector("[data-hint]").textContent = hint || hints[Math.min(ids.length, max)];
      tray.querySelector("button[type=submit]").disabled = ids.length < 2;
      boxes().forEach(function (box) {
        box.checked = ids.indexOf(box.value) >= 0;
        // Still focusable, so that ticking it can say why not.
        if (ids.length >= max && !box.checked) box.setAttribute("aria-disabled", "true"); else box.removeAttribute("aria-disabled");
      });
    };
    var changed = function () {
      var ids = picks();
      Array.prototype.forEach.call(slots.querySelectorAll(".tray-empty"), function (li) { li.remove(); });
      for (var i = ids.length; i < max; i++) {
        var empty = document.createElement("li");
        empty.className = "tray-empty";
        empty.setAttribute("aria-hidden", "true");
        slots.appendChild(empty);
      }
      history.replaceState(history.state, "", withPicks(location.href, ids));
      Array.prototype.forEach.call(document.querySelectorAll("a[href]"), function (a) {
        if (!tray.contains(a) && carries(a.href)) a.setAttribute("href", withPicks(a.href, ids));
      });
      Array.prototype.forEach.call(document.querySelectorAll("form[method=post][action]"), function (form) {
        var action = form.getAttribute("action");
        if (carries(action)) form.setAttribute("action", withPicks(action, ids));
      });
      chosen().forEach(function (li) {
        li.querySelector("a").setAttribute("href", withPicks(location.href, ids.filter(function (id) { return id !== li.dataset.id; })));
      });
      var clear = tray.querySelector(".tray-clear");
      clear.setAttribute("href", withPicks(location.href, []));
      clear.hidden = !ids.length;
      show();
    };
    document.addEventListener("change", function (e) {
      var box = e.target;
      if (box.name !== "compare") return;
      if (!box.checked) {
        chosen().forEach(function (li) { if (li.dataset.id === box.value) li.remove(); });
        return changed();
      }
      var name = box.closest(".resume-row").querySelector(".rec-name").textContent;
      if (picks().length >= max) return show(max + " is the most. Remove one to add " + name + ".");
      var slot = tray.querySelector("template").content.cloneNode(true).querySelector("li");
      slot.dataset.id = box.value;
      slot.querySelector(".tray-name").textContent = name;
      slot.querySelector("a").setAttribute("aria-label", "Remove " + name + " from the selection");
      var before = chosen();
      slots.insertBefore(slot, before.length ? before[before.length - 1].nextSibling : slots.firstChild);
      changed();
    });
    tray.addEventListener("click", function (e) {
      var link = e.target.closest("a");
      if (!link || e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      var li = link.closest("[data-id]"), at = chosen().indexOf(li);
      (li ? [li] : chosen()).forEach(function (one) { one.remove(); });
      changed();
      var left = chosen();                          // keyboard focus goes to the next one, not back to the top of the page
      (left.length ? left[Math.min(at, left.length - 1)].querySelector("a") : status).focus();
    });
    // The search form and the comparison send the picks in the order ticked, not in page order.
    document.addEventListener("formdata", function (e) {
      if (!e.target.hasAttribute("data-picks")) return;
      e.formData.delete("compare");
      picks().forEach(function (id) { e.formData.append("compare", id); });
    });
    show();
  }

  /* ---- Slow forms (job match, uploads): show progress and ignore a second submit ---- */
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
    var total = 0, problem = "";
    files.forEach(function (f) {
      total += f.size;
      if (f.size > input.dataset.maxFileBytes) problem = f.name + " is over " + input.dataset.maxFileSize + ".";
    });
    // Not ">": the server's limit also counts the rest of the form, so files that fill it never fit.
    if (total >= input.dataset.maxBatchBytes) problem = "These files must be under " + input.dataset.maxBatchSize + " together.";
    if (files.length > input.dataset.maxFiles) problem = "Please choose at most " + input.dataset.maxFiles + " files.";
    input.setCustomValidity(problem);
    Array.prototype.forEach.call(rows.children, function (row) {
      var fields = row.querySelectorAll("input");
      remember(row.dataset.file, fields[0].value, fields[1].value);
    });
    out.textContent = problem || (files.length ? files.length + (files.length === 1 ? " file" : " files") + " selected (" + formatSize(total) + ")" : "");
    rows.textContent = "";
    if (problem) return problem;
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
    return "";
  }
  var refused = document.querySelector("[data-typed]");
  if (refused) JSON.parse(refused.dataset.typed).forEach(function (t) { remember(t[0], t[1], t[2]); });
  Array.prototype.forEach.call(document.querySelectorAll("[data-dropzone]"), function (zone) {
    var input = zone.querySelector("input[type=file]");
    var out = zone.querySelector("[data-dropzone-file]");
    if (!input) return;
    var text = /\.txt/.test(input.accept);
    var depth = 0;
    zone.addEventListener("dragenter", function () { depth++; zone.classList.add("is-dragover"); });
    zone.addEventListener("dragleave", function () {
      depth = Math.max(0, depth - 1);
      if (!depth) zone.classList.remove("is-dragover");
    });
    zone.addEventListener("drop", function () { depth = 0; zone.classList.remove("is-dragover"); });
    function show() {
      var f = input.files && input.files[0], problem = "";
      if (out) out.textContent = f ? "Selected: " + f.name + " (" + formatSize(f.size) + ")" : "";
      if (input.multiple) {
        problem = showBatch(input, out);
      } else {
        // Not ">": the server's limit also counts the rest of the form. In a batch a wrong type is left to the server, so it doesn't stop the other files.
        problem = !f ? "" : f.size >= input.dataset.maxFileBytes
          ? f.name + " is too large. It must be under " + input.dataset.maxFileSize + "."
          : (text ? /\.(pdf|docx|txt)$/i : /\.(pdf|docx)$/i).test(f.name) ? ""
          : f.name + (text ? " is not a PDF, Word (.docx) or .txt file." : " is not a PDF or Word (.docx) file.");
        input.setCustomValidity(problem);
        if (problem && out) out.textContent = problem;
      }
      zone.classList.toggle("has-file", !!f && !problem);
      zone.classList.toggle("has-problem", !!problem);
      if (problem) input.setAttribute("aria-invalid", "true"); else input.removeAttribute("aria-invalid");
      var refusal = document.getElementById(input.id + "-problem");      // what the server said about the last file
      if (refusal) {
        input.setAttribute("aria-describedby", input.getAttribute("aria-describedby").replace(refusal.id + " ", ""));
        refusal.remove();
      }
    }
    input.addEventListener("change", show);
    if (input.files && input.files.length) show();     // not without a file: that would clear the server's message
  });
})();
