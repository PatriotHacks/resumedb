/* Small progressive enhancements. Every page works without this script. */
(function () {
  "use strict";

  /* ---- Home pages: full-height intro + scroll reveal ----
     Measures where the intro starts (and the phone bottom bar) so the hero
     fills exactly the first screen. Reveal uses IntersectionObserver only:
     no scroll listeners, so normal scrolling is untouched. */
  var intro = document.querySelector("[data-welcome-intro]");
  if (intro) {
    var sizeIntro = function () {
      var bar = document.getElementById("sidebar");
      var barH = bar && getComputedStyle(bar).flexDirection === "row" ? bar.offsetHeight : 0;
      var top = intro.getBoundingClientRect().top + window.scrollY;
      document.documentElement.style.setProperty("--intro-offset", Math.round(top + barH + 8) + "px");
    };
    sizeIntro();
    window.addEventListener("resize", sizeIntro, { passive: true });
  }

  var reveal = document.querySelectorAll("[data-reveal]");
  var calm = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reveal.length && "IntersectionObserver" in window && !calm) {
    document.documentElement.classList.add("js-reveal");
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (e.isIntersecting) {
          e.target.classList.add("is-revealed");
          io.unobserve(e.target); // reveal once; scrolling back up keeps it shown
        }
      });
    }, { rootMargin: "0px 0px -8% 0px", threshold: 0.12 });
    Array.prototype.forEach.call(reveal, function (el) { io.observe(el); });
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
