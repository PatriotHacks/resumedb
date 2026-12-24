/* Small progressive enhancements. Every page works without this script. */
(function () {
  "use strict";

  /* ---- Home pages: scroll-driven story ----
     Uses IntersectionObserver only (no scroll listeners), so normal scrolling
     is never slowed or taken over. Each [data-reveal="n"] box fades in once
     its top passes a line on screen; boxes with a higher n need to scroll a
     little further, so they appear one at a time. Scrolling back up past the
     line hides them again, last box first. */
  var root = document.documentElement;
  var story = document.querySelector("[data-story]");
  var calm = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var DONE_KEY = "resumedb.storyDone";

  function finishStory() {
    root.classList.remove("story-pending");
    try { sessionStorage.setItem(DONE_KEY, "1"); } catch (e) {}
  }

  var first = document.querySelector("[data-story-first]");
  if (first) {
    var sizeFirst = function () {
      var bar = document.getElementById("sidebar");
      var barH = bar && !root.classList.contains("story-pending") &&
        getComputedStyle(bar).flexDirection === "row" ? bar.offsetHeight : 0;
      var top = first.getBoundingClientRect().top + window.scrollY;
      root.style.setProperty("--intro-offset", Math.round(top + barH) + "px");
    };
    sizeFirst();
    window.addEventListener("resize", sizeFirst, { passive: true });
  }

  if (story && "IntersectionObserver" in window && !calm) {
    root.classList.add("story-ready", "story-live");
    var boxes = Array.prototype.slice.call(story.querySelectorAll("[data-reveal]"));
    var observers = [];
    // Changes are collected per frame and applied one after another (90 ms
    // apart): appearing in page order, disappearing in reverse. So even a fast
    // scroll that passes several lines at once still shows one box at a time.
    var pending = [], flushQueued = false;
    var flush = function () {
      flushQueued = false;
      var ins = pending.filter(function (p) { return p.show; }).sort(function (a, b) { return a.i - b.i; });
      var outs = pending.filter(function (p) { return !p.show; }).sort(function (a, b) { return b.i - a.i; });
      pending = [];
      outs.concat(ins).forEach(function (p, k) {
        p.el.style.transitionDelay = (k * 90) + "ms";
        p.el.classList.toggle("is-in", p.show);
      });
    };
    var onCross = function (entries) {
      entries.forEach(function (e) {
        var lineY = e.rootBounds ? e.rootBounds.bottom : window.innerHeight;
        // Shown once its top is above its line (and while it is scrolled off
        // the top); hidden again only when it drops back below the line.
        var show = e.boundingClientRect.top < lineY;
        if (show === e.target.classList.contains("is-in")) return;
        pending = pending.filter(function (p) { return p.el !== e.target; });
        pending.push({ el: e.target, show: show, i: boxes.indexOf(e.target) });
      });
      if (!flushQueued) { flushQueued = true; requestAnimationFrame(flush); }
    };
    var stepOf = function (el) { return parseInt(el.getAttribute("data-reveal"), 10) || 0; };
    // Each box gets the scroll position at which it appears. Normally that is
    // when its top passes a line near the bottom of the screen, a bit higher
    // for each later box in its section. Positions always increase in page
    // order with a minimum gap, so boxes appear one at a time (and hide in
    // exact reverse), and they are capped so the last box can still be
    // reached at the very bottom of the page. Each position is turned into
    // an IntersectionObserver line for that box.
    var SHIFT = 32; // the hidden state's translateY (see welcome.css)
    var build = function () {
      observers.forEach(function (o) { o.disconnect(); });
      observers = [];
      var h = window.innerHeight;
      var maxScroll = Math.max(0, document.documentElement.scrollHeight - h);
      var spacing = Math.max(56, h * 0.09);
      var gap = 80;
      var tops = boxes.map(function (el) {
        var shift = 0;
        try { shift = new DOMMatrixReadOnly(getComputedStyle(el).transform).m42 || 0; } catch (err) {}
        return el.getBoundingClientRect().top - shift + window.scrollY;
      });
      var at = boxes.map(function (el, i) { return tops[i] + SHIFT - (h * 0.94 - stepOf(el) * spacing); });
      for (var i = 1; i < at.length; i++) if (at[i] > 0) at[i] = Math.max(at[i], at[i - 1] + gap);
      var cap = maxScroll - 4;
      for (var j = at.length - 1; j >= 0; j--) {
        if (at[j] > cap) at[j] = cap;
        cap = at[j] - gap;
      }
      boxes.forEach(function (el, k) {
        var line = tops[k] + SHIFT - at[k];       // viewport y of this box's line
        var o = new IntersectionObserver(onCross,
          { rootMargin: "0px 0px " + Math.round(line - h) + "px 0px", threshold: 0 });
        o.observe(el);
        observers.push(o);
      });
    };
    build();

    // "Leave" fade: [data-leave] elements fade out (sliding up) once they are
    // scrolled past a line near the top of the screen, and return when scrolled
    // back. Visible on load and whenever on screen at rest.
    var leavers = Array.prototype.slice.call(story.querySelectorAll("[data-leave]"));
    var leaveObservers = [];
    var buildLeave = function () {
      leaveObservers.forEach(function (o) { o.disconnect(); });
      leaveObservers = [];
      var topLine = Math.round(window.innerHeight * 0.18);
      leavers.forEach(function (el) {
        var o = new IntersectionObserver(function (entries) {
          entries.forEach(function (e) {
            var gone = !e.isIntersecting && e.boundingClientRect.bottom <= topLine + 1;
            el.style.transitionDelay = "0ms";
            el.classList.toggle("is-gone", gone);
          });
        }, { rootMargin: "-" + topLine + "px 0px 0px 0px", threshold: 0 });
        o.observe(el);
        leaveObservers.push(o);
      });
    };
    buildLeave();
    var resizeTimer;
    window.addEventListener("resize", function () {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () { build(); buildLeave(); }, 150);
    }, { passive: true });

    // The upload form stays fully visible while it is being used (typing,
    // choosing a file, a validation message), until it leaves the screen.
    Array.prototype.forEach.call(story.querySelectorAll("[data-hold]"), function (el) {
      var hold = function () { el.classList.add("is-held"); };
      ["focusin", "input", "change", "pointerdown"].forEach(function (t) { el.addEventListener(t, hold); });
      el.addEventListener("invalid", hold, true);
      new IntersectionObserver(function (entries) {
        entries.forEach(function (e) {
          if (!e.isIntersecting && !el.contains(document.activeElement)) el.classList.remove("is-held");
        });
      }).observe(el);
    });

    // The story counts as finished when ANY of these happens, so the sidebar
    // can't be missed (browsers differ in how they report a thin element at
    // the very bottom): the end marker comes (nearly) into view, the last box
    // has been revealed, or the page is scrolled to within 48px of the bottom.
    var end = story.querySelector("[data-story-end]");
    if (end) {
      new IntersectionObserver(function (entries) {
        if (entries.some(function (e) { return e.isIntersecting; })) finishStory();
      }, { rootMargin: "0px 0px 64px 0px" }).observe(end);
    }
    var lastBox = boxes[boxes.length - 1];
    if (lastBox) {
      new MutationObserver(function () {
        if (lastBox.classList.contains("is-in")) finishStory();
      }).observe(lastBox, { attributes: true, attributeFilter: ["class"] });
    }
    var nearBottom = function () {
      var el = document.documentElement;
      if (window.scrollY + window.innerHeight >= el.scrollHeight - 48) finishStory();
    };
    // Passive and read-only: it never delays or changes scrolling.
    window.addEventListener("scroll", nearBottom, { passive: true });
    window.addEventListener("load", nearBottom);
  } else if (story) {
    // No animation possible (or reduce motion): show everything, sidebar included.
    root.classList.remove("story-ready");
    finishStory();
  }

  // Back/forward cache can restore an old page state: re-check the sidebar.
  window.addEventListener("pageshow", function () {
    try { if (sessionStorage.getItem(DONE_KEY) === "1") root.classList.remove("story-pending"); } catch (e) {}
  });

  var skip = document.querySelector("[data-story-skip]");
  if (skip) {
    skip.addEventListener("click", function (e) {
      var end = document.getElementById("story-end");
      if (!end) return;
      e.preventDefault();
      finishStory();
      window.scrollTo({ top: document.documentElement.scrollHeight, behavior: calm ? "auto" : "smooth" });
      // Move keyboard focus into the sidebar that just appeared.
      var home = document.querySelector("#sidebar .nav-item");
      (home || end).focus({ preventScroll: true });
    });
  }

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
