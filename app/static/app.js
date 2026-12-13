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
    var observers = {};
    var onCross = function (entries) {
      entries.forEach(function (e) {
        var lineY = e.rootBounds ? e.rootBounds.bottom : window.innerHeight;
        // Shown while past the line, and stays shown once it has scrolled
        // off the top; hidden only when it is back below the line.
        e.target.classList.toggle("is-in", e.isIntersecting || e.boundingClientRect.top < lineY);
      });
    };
    var observerFor = function (step) {
      if (!observers[step]) {
        observers[step] = new IntersectionObserver(onCross,
          { rootMargin: "0px 0px -" + (6 + step * 10) + "% 0px", threshold: 0 });
      }
      return observers[step];
    };
    Array.prototype.forEach.call(story.querySelectorAll("[data-reveal]"), function (el) {
      observerFor(parseInt(el.getAttribute("data-reveal"), 10) || 0).observe(el);
    });
    root.classList.add("story-ready");

    var end = story.querySelector("[data-story-end]");
    if (end) {
      new IntersectionObserver(function (entries) {
        if (entries.some(function (e) { return e.isIntersecting; })) finishStory();
      }).observe(end);
    }
  } else if (story) {
    finishStory(); // no animation possible: show everything, sidebar included
  }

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
