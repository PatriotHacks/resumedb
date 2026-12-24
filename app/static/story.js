/* Loaded in <head> without defer, so that it runs before first paint; see base.html. */
(function () {
  try {
    var d = document.documentElement;
    if (!("IntersectionObserver" in window)) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    d.classList.add("story-ready");
    if (document.currentScript.hasAttribute("data-staff") && sessionStorage.getItem("resumedb.storyDone") !== "1") {
      d.classList.add("story-pending");
    }
    setTimeout(function () {
      if (!d.classList.contains("story-live")) d.classList.remove("story-ready", "story-pending");
    }, 2500);
  } catch (e) {}
})();
