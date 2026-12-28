/* Resume detail page: Document / Text tabs and the in-browser document viewer.

   The viewer fetches the stored file byte for byte from the app itself and
   draws it locally; nothing is sent to any outside service.
   - PDF:  PDF.js renders each page onto a <canvas>. PDF.js never runs
           JavaScript embedded in a PDF (scripting is off), and links/forms
           are not rendered, so a file can't act on the page.
   - DOCX: docx-preview converts the document to HTML off-screen. The result
           is cleaned (scripts, event attributes and links removed) and shown
           in an <iframe sandbox=""> with its own strict CSP, so even if
           something slipped through it could not run.
   If the file can't be shown, the Text tab is opened with the reason. */
(function () {
  "use strict";

  var card = document.querySelector("[data-doc-tabs]");
  if (!card) return;

  /* ---- Tabs ---------------------------------------------------------------- */
  var tablist = card.querySelector("[data-tablist]");
  var tabs = Array.prototype.slice.call(card.querySelectorAll('[role="tab"]'));
  var panels = {
    doc: card.querySelector('[data-panel="doc"]'),
    text: card.querySelector('[data-panel="text"]')
  };
  var reasonBox = card.querySelector("[data-doc-reason]");
  var fit = function () {};        // draws the PDF again if the viewer's width changed; set once there is one

  function select(tab, focus) {
    tabs.forEach(function (t) {
      var on = t === tab;
      t.setAttribute("aria-selected", on ? "true" : "false");
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
    });
    if (focus) tab.focus();
    fit();
  }
  tablist.hidden = false;
  // A page of paper is unreadable at the width of a phone, so the text comes first there.
  var phone = window.matchMedia("(max-width: 600px)").matches;
  select(!phone && tabs.filter(function (t) { return t.getAttribute("aria-selected") === "true"; })[0] || tabs[1]);
  tabs.forEach(function (tab, i) {
    tab.addEventListener("click", function () { select(tab); });
    tab.addEventListener("keydown", function (e) {
      var next = null;
      if (e.key === "ArrowRight") next = tabs[(i + 1) % tabs.length];
      if (e.key === "ArrowLeft") next = tabs[(i - 1 + tabs.length) % tabs.length];
      if (e.key === "Home") next = tabs[0];
      if (e.key === "End") next = tabs[tabs.length - 1];
      if (next) { e.preventDefault(); select(next, true); }
    });
  });

  /* ---- Viewer -------------------------------------------------------------- */
  var viewer = card.querySelector("[data-doc-viewer]");
  if (!viewer) return;
  var status = viewer.querySelector("[data-doc-status]");

  function fail(why) {
    if (status) status.textContent = "This document couldn't be displayed.";
    if (reasonBox) {
      reasonBox.textContent = "The document couldn't be displayed (" + why + "), so its text is shown instead. " +
        "You can still download the original.";
      reasonBox.hidden = false;
    }
    select(tabs[1]);
  }

  function load() {
    return fetch(viewer.getAttribute("data-src"), { credentials: "same-origin" }).then(function (r) {
      if (!r.ok) throw new Error("the file could not be loaded");
      return r.arrayBuffer();
    });
  }

  /* PDF: one canvas per page, sized to the viewer width (sharp on HiDPI). */
  function showPdf(buffer) {
    var lib = window.pdfjsLib;
    if (!lib) throw new Error("the PDF viewer did not load");
    lib.GlobalWorkerOptions.workerSrc = viewer.getAttribute("data-worker");
    return lib.getDocument({
      data: new Uint8Array(buffer),
      isEvalSupported: false,      // never compile code from the file
      enableXfa: false,
      disableFontFace: false
    }).promise.then(function (pdf) {
      var pages = document.createElement("div");
      pages.className = "rec-pages";
      var latest = 0;
      var renderAll = function () {
        var run = ++latest;        // a newer drawing ends the one that is still going on
        var width = Math.max(280, viewer.clientWidth - 32);
        pages.textContent = "";
        var chain = Promise.resolve();
        for (var n = 1; n <= pdf.numPages; n++) {
          (function (num) {
            chain = chain.then(function () { return run === latest && pdf.getPage(num); }).then(function (page) {
              if (run !== latest) return;
              var base = page.getViewport({ scale: 1 });
              var scale = width / base.width;
              var ratio = window.devicePixelRatio || 1;
              var vp = page.getViewport({ scale: scale * ratio });
              var canvas = document.createElement("canvas");
              canvas.className = "rec-page";
              canvas.width = Math.floor(vp.width);
              canvas.height = Math.floor(vp.height);
              canvas.style.width = Math.floor(vp.width / ratio) + "px";
              canvas.setAttribute("role", "img");
              canvas.setAttribute("aria-label", "Page " + num + " of " + pdf.numPages);
              pages.appendChild(canvas);
              return page.render({ canvasContext: canvas.getContext("2d"), viewport: vp }).promise;
            });
          })(n);
        }
        return chain;
      };
      viewer.textContent = "";
      card.querySelector("[data-doc-pages]").textContent = ", " + pdf.numPages + (pdf.numPages === 1 ? " page" : " pages");
      // Screen-reader and keyboard users: the pages below are images, so offer the text
      // version first (visible when focused).
      var alt = document.createElement("button");
      alt.type = "button";
      alt.className = "rec-text-alt";
      alt.textContent = "This document is shown as page images. Read the text version instead.";
      alt.addEventListener("click", function () { select(tabs[1], true); });
      viewer.appendChild(alt);
      viewer.appendChild(pages);
      var lastWidth = viewer.clientWidth, timer;
      fit = function () {
        var now = viewer.clientWidth;             // 0 while the Text tab is open
        if (now && Math.abs(now - lastWidth) > 40) {
          lastWidth = now;
          renderAll().catch(function () { fail("it could not be drawn again"); });
        }
      };
      window.addEventListener("resize", function () {
        clearTimeout(timer);
        timer = setTimeout(fit, 200);
      });
      return renderAll();
    });
  }

  /* DOCX: render off-screen, clean, then show inside a fully sandboxed iframe. */
  function clean(root) {
    Array.prototype.forEach.call(root.querySelectorAll("script, iframe, object, embed, link, meta, base, form"),
      function (el) { el.remove(); });
    Array.prototype.forEach.call(root.querySelectorAll("*"), function (el) {
      Array.prototype.slice.call(el.attributes).forEach(function (a) {
        var name = a.name.toLowerCase(), value = (a.value || "").trim().toLowerCase();
        if (name.indexOf("on") === 0) el.removeAttribute(a.name);
        else if ((name === "href" || name === "src" || name === "xlink:href" || name === "action") &&
                 !(name === "src" && value.indexOf("data:image/") === 0)) el.removeAttribute(a.name);
      });
    });
  }

  // Word pages have a fixed paper width; shrink them to fit narrow viewers.
  // (No scripts may run in the sandboxed frame, so this is plain CSS.)
  function zoomSteps() {
    var css = "";
    [840, 760, 680, 600, 520, 440, 380, 330].forEach(function (w) {
      css += "@media (max-width:" + w + "px){.docx-wrapper>section.docx{zoom:" + ((w - 40) / 860).toFixed(2) + "}}";
    });
    return css;
  }

  // Word's bullets are codes that only its Symbol and Wingdings fonts know. Elsewhere they are empty boxes.
  var BULLETS = { "\uf0b7": "\u2022", "\uf0a7": "\u25aa", "\uf0d8": "\u27a2", "\uf0fc": "\u2713", "\uf076": "\u2756", "\uf0a8": "\u25c7" };
  var CODES = /[\uf076\uf0a7\uf0a8\uf0b7\uf0d8\uf0fc]/g;
  // The font goes too, in the rules that hold such a code only: a Symbol font need not have the ordinary character.
  function plainBullets(text) {
    return text.replace(/\{[^{}]*[\uf076\uf0a7\uf0a8\uf0b7\uf0d8\uf0fc][^{}]*\}/g, function (rule) {
      return rule.replace(/font-family:[^;}]*(Symbol|Wingdings)[^;}]*/gi, "font-family: inherit");
    }).replace(CODES, function (c) { return BULLETS[c]; });
  }

  function showDocx(buffer) {
    if (!window.docx || !window.JSZip) throw new Error("the Word viewer did not load");
    var body = document.createElement("div");
    var styles = document.createElement("div");
    return window.docx.renderAsync(buffer, body, styles, {
      inWrapper: true,
      useBase64URL: true,          // images as data: URLs (the sandbox has no blob access)
      ignoreLastRenderedPageBreak: true,
      renderHeaders: true,
      renderFooters: true,
      experimental: false
    }).then(function () {
      clean(body);
      clean(styles);
      var css = Array.prototype.map.call(styles.querySelectorAll("style"), function (s) {
        return s.textContent;
      }).join("\n");
      var doc = "<!doctype html><html><head><meta charset=\"utf-8\">" +
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:\">" +
        "<style>html,body{margin:0;background:#E8F0F2}.docx-wrapper{background:#E8F0F2!important;padding:16px!important}" +
        ".docx-wrapper>section.docx{box-shadow:0 4px 18px rgba(29,64,80,.14)!important;margin-bottom:16px!important}" +
        zoomSteps() + "</style>" +
        "<style>" + css.replace(/<\/style/gi, "<\\/style") + "</style></head><body>" + body.innerHTML + "</body></html>";
      var frame = document.createElement("iframe");
      frame.className = "rec-docx-frame";
      frame.setAttribute("sandbox", "");               // no scripts, no same-origin, no navigation
      frame.setAttribute("referrerpolicy", "no-referrer");
      frame.setAttribute("title", viewer.getAttribute("aria-label") || "Resume document");
      frame.srcdoc = plainBullets(doc);
      viewer.textContent = "";
      // The frame stays blank for a moment while it lays the document out.
      if (status) {
        status.textContent = "Preparing the document…";
        status.classList.add("is-over");
        frame.addEventListener("load", function () { status.remove(); });
        viewer.appendChild(status);
      }
      viewer.appendChild(frame);
    });
  }

  var start = function () {
    var kind = viewer.getAttribute("data-kind");
    load().then(function (buffer) {
      return kind === "pdf" ? showPdf(buffer) : showDocx(buffer);
    }).catch(function (err) {
      fail((err && err.message) || "unknown error");
    });
  };
  // The file is fetched once its tab is open. The library scripts load with `defer` before this one, so they are ready.
  fit = function () {
    if (!viewer.clientWidth) return;
    fit = function () {};
    start();
  };
  fit();
})();
