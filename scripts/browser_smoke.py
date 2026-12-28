"""Browser smoke test: the document viewer (PDF.js and docx-preview), the home pages and narrow-screen layout.

Starts the app on a free local port with a throwaway data folder, uploads a fake PDF and a
fake Word file through the uploader page, opens each from the library, and checks that
the pages draw, nothing errors in the console, and no page scrolls sideways at 320 px.

    pip install -r requirements-dev.txt && playwright install chromium
    python scripts/browser_smoke.py            # PW_CHANNEL=chrome to use installed Chrome
"""
import logging
import os
import re
import sys
import tempfile
import threading
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from playwright.sync_api import sync_playwright  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

from app import create_app  # noqa: E402
from app.data.models import Resume, Role, StoredFile  # noqa: E402
from app.services.resume_fields import extract_fields  # noqa: E402
from tests.cross_industry import JOBS, RESUMES  # noqa: E402
from tests.fixtures_util import make_docx, make_pdf  # noqa: E402

logging.getLogger("werkzeug").setLevel(logging.ERROR)
TEXT = "Vera Viewer\nData Engineer\nviewer.test@example.com | (555) 010-9999\nSKILLS\nPython, Docker\nEXPERIENCE\nEngineer, Example Corp, 2019 - 2024\n"
failures = []


def check(ok, message):
    print(("PASS " if ok else "FAIL ") + message)
    if not ok:
        failures.append(message)


INK = """() => { const c = document.querySelector('.rec-page'); if (!c) return 0;
  const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0;
  for (let i = 0; i < d.length; i += 16) if (d[i] < 200) n++; return n; }"""


def settle(page):
    """Wait until no style is still changing: a page read in its first moment can show a link's default colours. Also without scripts."""
    for _ in range(100):
        if page.evaluate("document.readyState === 'complete' && document.getAnimations().every(a => a.playState === 'finished')"):
            return
        page.wait_for_timeout(50)


def switch_role(context, base, role):
    """Choose the preview role the way the page does: with the CSRF token from the form."""
    html = context.request.get(base + "/welcome/").text()
    token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    context.request.post(base + "/preview-role", form={"role": role, "csrf_token": token})


def main():
    data_dir = tempfile.mkdtemp(prefix="resumedb-smoke-")
    app = create_app({"TESTING": True, "CSRF_ENABLED": True, "SECRET_KEY": "smoke", "RESUMEDB_DATA_DIR": data_dir})
    server = make_server("127.0.0.1", 0, app, threaded=True)
    base = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    files = {"vera.pdf": make_pdf(TEXT), "wade.docx": make_docx(TEXT.replace("Vera", "Wade"))}
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PW_CHANNEL") or None)
        up = browser.new_context()
        switch_role(up, base, "uploader")
        page = up.new_page()
        for name, content in files.items():
            page.goto(base + "/upload/")
            page.set_input_files("#resume", files={"name": name, "mimeType": "application/octet-stream", "buffer": content})
            page.fill("#name", name.split(".")[0].title() + " Viewer")
            page.fill("#email", name.split(".")[0] + "@example.com")
            page.click("button[type=submit]")
            page.wait_for_url("**/upload/done")
            check(True, f"uploaded {name} through the uploader page")

        # A single file is checked before sending too, and a form that is being sent says so.
        page.goto(base + "/upload/")
        said = []
        for name, size in (("notes.txt", 5), ("huge.pdf", 10 * 1024 * 1024), ("fine.pdf", 5)):
            page.set_input_files("#resume", files={"name": name, "mimeType": "application/octet-stream", "buffer": b"x" * size})
            said.append((page.evaluate("document.getElementById('resume').checkValidity()"), page.inner_text("#resume-chosen")))
        check([ok for ok, _ in said] == [False, False, True] and all(words for _, words in said),
              f"a single file of the wrong type or size is stopped before sending {said}")
        page.set_input_files("#resume", files={"name": "notes.txt", "mimeType": "application/octet-stream", "buffer": b"x"})
        page.set_input_files("#resume", files=[])                 # the choice is cancelled: its message goes too
        check(page.inner_text("#resume-chosen") == "" and not page.evaluate("document.getElementById('resume').validity.customError")
              and page.locator(".has-problem").count() == 0, "taking back a refused file takes back its message")
        page.set_input_files("#resume", files={"name": "fine.pdf", "mimeType": "application/octet-stream", "buffer": b"x"})
        page.click("main button[type=submit]")                    # name and email are missing: nothing is sent
        idle = page.locator("[data-busy-status]").is_hidden() and page.locator("main button[type=submit]").is_enabled()
        page.fill("#name", "Busy Viewer")
        page.fill("#email", "busy@example.com")
        page.evaluate("document.querySelector('main form').addEventListener('submit', e => e.preventDefault())")
        page.click("main button[type=submit]")
        check(idle and page.locator("[data-busy-status]").is_visible() and page.locator("main button[type=submit]").is_disabled(),
              "an upload shows that it is running, a refused form doesn't")

        # Several files at once: one name and email each, limits checked before sending, a result per file.
        bulk_errors = []
        page.on("pageerror", lambda e: bulk_errors.append(str(e)))
        page.set_viewport_size({"width": 320, "height": 700})
        page.goto(base + "/upload/")
        page.click("text=Upload up to 20 at once")
        octet = "application/octet-stream"
        page.set_input_files("#resumes", files=[{"name": f"many-{i}.pdf", "mimeType": octet, "buffer": b"x"} for i in range(21)])
        check("at most 20 files" in page.inner_text("#resumes-chosen") and page.locator(".up-file").count() == 0
              and not page.evaluate("document.getElementById('resumes').checkValidity()"), "21 files are stopped before sending")
        page.set_input_files("#resumes", files=[
            {"name": "bea.pdf", "mimeType": octet, "buffer": make_pdf(TEXT.replace("Vera", "Bea").replace("9999", "7777"))},
            {"name": "broken-" + "w" * 60 + ".pdf", "mimeType": octet, "buffer": b"not a pdf"},
            {"name": "vera-again.pdf", "mimeType": octet, "buffer": files["vera.pdf"]}])
        for i, who in enumerate(("Bea", "Broken", "Vera")):
            page.locator(".up-file").nth(i).get_by_label("Full name").fill(who + " Viewer")
            page.locator(".up-file").nth(i).get_by_label("Email").fill(who.lower() + "@example.com")
        form_width = page.evaluate("document.documentElement.scrollWidth")
        page.click("button[type=submit]")
        page.wait_for_selector(".up-results")
        statuses = page.locator(".up-status").all_inner_texts()
        check(statuses == ["Stored", "Rejected", "Duplicate"], f"a mixed batch reports each file {statuses}")
        result_width = page.evaluate("document.documentElement.scrollWidth")
        check(form_width <= 320 and result_width <= 320 and not bulk_errors,
              f"bulk form and results fit a 320 px screen (page widths {form_width}, {result_width}), no page errors {bulk_errors[:2]}")

        # A real file on disk: browsers send its contents again on reload, but not those of the in-memory files above.
        page.goto(base + "/upload/bulk")
        on_disk = os.path.join(data_dir, "dana.pdf")
        with open(on_disk, "wb") as f:
            f.write(make_pdf(TEXT.replace("Vera", "Dana").replace("9999", "6666")))
        page.set_input_files("#resumes", on_disk)
        page.get_by_label("Full name").fill("Dana Viewer")
        page.get_by_label("Email").fill("dana@example.com")
        page.click("button[type=submit]")
        page.wait_for_selector(".up-results")
        first = page.locator(".up-status").all_inner_texts()
        page.reload()
        again = page.locator(".up-status").all_inner_texts()
        check(first == ["Stored"] and again == ["Duplicate"], f"reloading bulk results stores nothing twice {first} {again}")
        page.goto(base + "/upload/bulk")
        pick = [{"name": f"late-{i}.pdf", "mimeType": octet, "buffer": b"x"} for i in range(21)]
        page.set_input_files("#resumes", files=pick[:2])
        page.get_by_label("Full name").nth(1).fill("Late Viewer")
        page.set_input_files("#resumes", files=pick[1:3])
        kept = page.get_by_label("Full name").nth(0).input_value()
        page.evaluate("document.getElementById('resumes').dataset.maxFiles = 99")          # so that the server refuses the batch
        page.set_input_files("#resumes", files=pick)
        for i in range(21):
            page.get_by_label("Full name").nth(i).fill(f"Late Viewer {i}")
            page.get_by_label("Email").nth(i).fill(f"late{i}@example.com")
        with page.expect_navigation():
            page.click("button[type=submit]")
        page.set_input_files("#resumes", files=pick[3:5])
        back = [page.get_by_label(label).nth(1).input_value() for label in ("Full name", "Email")]
        check(kept == "Late Viewer" and back == ["Late Viewer 4", "late4@example.com"] and not bulk_errors,
              f"names typed for files come back when the files are chosen again, also after a refused batch {kept} {back}")
        # Names that every JavaScript object already has something under.
        odd = [{"name": name, "mimeType": octet, "buffer": b"x"} for name in ("constructor", "toString", "__proto__")]
        page.set_input_files("#resumes", files=odd)
        shown = page.locator("[data-file-rows] fieldset").count()
        for i in range(shown):
            page.get_by_label("Full name").nth(i).fill(f"Odd Viewer {i}")
        page.set_input_files("#resumes", files=odd[::-1])
        back = [page.get_by_label("Full name").nth(i).input_value() for i in range(page.locator("[data-file-rows] fieldset").count())]
        check(back == ["Odd Viewer 2", "Odd Viewer 1", "Odd Viewer 0"] and not bulk_errors,
              f"files called like a built-in property keep their names too {back} {bulk_errors[:2]}")
        page.evaluate("""() => { const d = new DataTransfer(), i = document.getElementById("resumes");
          for (let n = 0; n < 5; n++) d.items.add(new File([new Uint8Array(10 * 1024 * 1024)], n + ".pdf"));
          i.files = d.files; i.dispatchEvent(new Event("change")); }""")
        check("must be under 50 MB together" in page.inner_text("#resumes-chosen")
              and not page.evaluate("document.getElementById('resumes').checkValidity()"), "exactly 50 MB is stopped with a correct message")

        ctx = browser.new_context(viewport={"width": 1280, "height": 900})
        switch_role(ctx, base, "recruiter")
        pg = ctx.new_page()
        errors = []
        pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(base + "/recruiter/")
        pg.locator(".rec-name", has_text="Vera Viewer").click()
        pg.wait_for_timeout(2500)
        check(pg.evaluate(INK) > 200, "PDF page is drawn by PDF.js")
        # A PDF of several pages keeps its pages and fills the viewer, however the window changes meanwhile.
        store = app.extensions["resumedb_store"]
        long_pdf = store.add_resume(Resume("Lena Pages", "Python", email="lena@example.com"), StoredFile("lena.pdf", "application/pdf", make_pdf(TEXT * 40)))
        size = """() => { const p = [...document.querySelectorAll(".rec-page")], v = document.querySelector(".rec-viewer");
          return [p.length, new Set(p.map(c => c.getAttribute("aria-label"))).size, p.every(c => Math.abs(c.offsetWidth - (v.clientWidth - 32)) < 3)]; }"""
        pg.goto(base + f"/recruiter/resumes/{long_pdf.id}")
        pg.locator(".rec-page").nth(4).wait_for()
        for w in (1100, 700, 1200, 800):
            pg.set_viewport_size({"width": w, "height": 900})
            pg.wait_for_timeout(230)
        pg.wait_for_timeout(1500)
        quick = pg.evaluate(size)
        pg.click("#tab-text")
        pg.set_viewport_size({"width": 1280, "height": 900})
        pg.wait_for_timeout(600)
        pg.click("#tab-doc")
        pg.wait_for_timeout(1500)
        hidden = pg.evaluate(size)
        check(quick == hidden == [quick[0], quick[0], True] and quick[0] > 4,
              f"PDF pages are drawn once each and at full width after resizing, also behind the Text tab {quick} {hidden}")
        store.delete_resume(long_pdf.id)
        pg.goto(base + "/recruiter/")
        pg.locator(".rec-name", has_text="Wade Viewer").click()
        pg.wait_for_timeout(2000)
        check("Wade Viewer" in pg.frame_locator("iframe.rec-docx-frame").locator("body").inner_text(), "Word file is rendered")
        check(not errors, f"no console errors {errors[:2]}")

        # Home pages: everything can be seen and used from the start, with and without scripts and motion.
        unseen = """() => [...document.querySelectorAll("nav[aria-label=Main] a, main h1, main h2, main h3, main p, main a, .page-foot p")].filter(e =>
          e.getClientRects().length && !e.checkVisibility({ opacityProperty: true, visibilityProperty: true })
          || [...function* () { for (let n = e; n.parentElement; n = n.parentElement) yield n }()].some(n => getComputedStyle(n).opacity !== "1"))
          .map(e => e.textContent.trim())"""
        moving = "() => document.getAnimations().filter(a => a.playState !== 'finished').length"
        for role, path in (("recruiter", "/welcome/"), ("admin", "/welcome/"), ("uploader", "/upload/home")):
            faults = []
            for kind, options in {"plain": {}, "no scripts": {"java_script_enabled": False}, "reduced motion": {"reduced_motion": "reduce"}}.items():
                home = browser.new_context(viewport={"width": 1280, "height": 800}, **options)
                switch_role(home, base, role)
                hpg = home.new_page()
                hpg.on("pageerror", lambda e: faults.append(str(e)))
                for w in (320, 390, 768, 1024, 1280):
                    hpg.set_viewport_size({"width": w, "height": 800})
                    hpg.goto(base + path)
                    settle(hpg)
                    if hpg.evaluate(unseen) or hpg.evaluate("document.documentElement.scrollWidth") > w:
                        faults.append(f"{kind} {w}")
                    if not hpg.locator("nav[aria-label=Main] a[aria-current]").is_visible():
                        faults.append(f"{kind} {w}: navigation")
                if kind == "reduced motion":
                    hpg.wait_for_timeout(100)
                    if hpg.evaluate(moving):
                        faults.append("moves")
                if kind == "plain":
                    # With the keyboard on a phone: focus is always on screen, not behind the bar at the bottom, and has a ring.
                    hpg.set_viewport_size({"width": 390, "height": 700})
                    hpg.goto(base + path)
                    for _ in range(hpg.locator("a, button, input, select").count()):
                        hpg.keyboard.press("Tab")
                        lost = hpg.evaluate("""() => { const e = document.activeElement; if (e === document.body) return "";
                          const r = e.getBoundingClientRect(), bar = document.querySelector("nav[aria-label=Main]"), s = getComputedStyle(e), after = getComputedStyle(e, "::after"),
                            zone = getComputedStyle(e.parentElement), low = bar && !bar.contains(e) ? bar.getBoundingClientRect().top : innerHeight;
                          const ring = [s, after, zone].some(x => x.outlineStyle === "solid" && parseFloat(x.outlineWidth) >= 2);
                          return ring && r.top < low && r.bottom > 0 && Math.min(r.bottom, low) - Math.max(r.top, 0) > 10 ? "" : e.outerHTML.slice(0, 80); }""")
                        faults += [f"focus: {lost}"] if lost else []
                home.close()
            check(not faults, f"{role} home: all visible, navigation included, at five widths, without scripts and with reduced motion; focus stays visible {faults[:3]}")

        # The sidebar looks the same for every role: size, brand, entries and the current page's mark, and it holds the notice.
        sidebar_look = """() => { const of = (s, rect) => { const e = document.querySelector(s), c = getComputedStyle(e), r = e.getBoundingClientRect();
            return [s, r.height, ...(rect ? [r.x, r.y, r.width] : []), c.backgroundColor, c.color, c.fontSize, c.fontWeight, c.flexDirection]; };
          return [of(".sidebar", true), of(".sidebar .brand", true), of(".nav", true), of(".nav-item[aria-current]", innerWidth > 600), of(".nav-item:not([aria-current])"),
            of(".preview-note", true)].map(x => x.join(" ")).concat(document.querySelector(".sidebar").contains(document.querySelector(".preview-note"))); }"""
        looks = {}
        for role, path in (("uploader", "/upload/home"), ("recruiter", "/welcome/"), ("admin", "/welcome/")):
            side = browser.new_context()
            switch_role(side, base, role)
            spg = side.new_page()
            for w in (1440, 820, 390):
                spg.set_viewport_size({"width": w, "height": 900})
                spg.goto(base + path)
                settle(spg)
                look = spg.evaluate(sidebar_look)
                looks[role, w] = [part for part in look if w <= 600 or not str(part).startswith(".nav ")]      # its height depends on the entries
            side.close()
        differ = [(role, w, a, b) for (role, w), look in looks.items() for a, b in zip(looks["recruiter", w], look) if a != b]
        check(not differ and all(look[-1] is True for look in looks.values()), f"the sidebar looks the same for every role at three widths and holds the preview notice {differ[:2]}")

        narrow = browser.new_context(viewport={"width": 320, "height": 700}, has_touch=True)
        switch_role(narrow, base, "admin")
        npg = narrow.new_page()
        for path in ("/welcome/", "/recruiter/", "/recruiter/match/", "/recruiter/admin/"):
            npg.goto(base + path)
            npg.wait_for_timeout(400)
            width = npg.evaluate("document.documentElement.scrollWidth")
            check(width <= 320, f"{path} fits a 320 px screen (page width {width})")
        app.extensions["resumedb_store"].add_person("Longname" * 10, "longmail" * 7 + "@example.com", Role.UPLOADER)
        app.extensions["resumedb_store"].add_person("Alex Sample", "alexandria.sample@example.com", Role.UPLOADER)
        wide, broken = [], []
        for w in (320, 820, 900, 1001, 1200):
            npg.set_viewport_size({"width": w, "height": 700})
            npg.goto(base + "/recruiter/admin/")
            broken += npg.evaluate("""() => [...document.querySelectorAll('.admin-email')].filter(e => {
              const r = document.createRange(); r.selectNodeContents(e);
              return e.textContent.length <= 30 && r.getClientRects().length > 1; }).map(e => innerWidth + ' ' + e.textContent)""")
            for summary in npg.locator("main summary").all():
                summary.click()
            wide += [w] if npg.evaluate("document.documentElement.scrollWidth") > w or npg.evaluate(
                "(e => e.scrollWidth > e.clientWidth)(document.querySelector('.table-wrap'))") else []
        check(not wide, f"a long name fits the people list with every question open (too wide at: {wide})")
        check(not broken, f"ordinary emails stay on one line in the people list {broken}")
        npg.set_viewport_size({"width": 320, "height": 700})
        # Filters open, then a resume with a long tag and note.
        npg.goto(base + "/recruiter/?min_years=1&sort=name")
        width = npg.evaluate("document.documentElement.scrollWidth")
        closed = not npg.locator("#skills").is_visible() and npg.get_by_role("link", name="Remove filter Minimum years: 1", exact=True).count() == 1
        npg.click(".rec-filters summary")
        width = max(width, npg.evaluate("document.documentElement.scrollWidth"))
        check(closed and npg.locator("#skills").is_visible() and width <= 320, f"applied filters are listed, and the library filters fit a 320 px screen (page width {width})")
        npg.locator(".rec-name").first.click()
        npg.fill("#tag", "W" * 40)
        npg.click("text=Add tag")
        npg.fill("#note-new", "Call back " + "n" * 200)
        npg.click("text=Save note")
        npg.locator(".rec-note-actions summary").first.click()
        npg.wait_for_timeout(400)
        width = npg.evaluate("document.documentElement.scrollWidth")
        check(npg.locator(".rec-tag-list li").count() == 1 and npg.locator(".rec-note-list > li").count() == 1 and width <= 320,
              f"a tag and a note are saved and fit a 320 px screen (page width {width})")
        npg.click("text=Back to library")
        check("min_years=1" in npg.url and "sort=name" in npg.url, "back to library keeps the filters")
        # Tag filter limit: 20 are applied, 21 are refused with everything still ticked.
        store = app.extensions["resumedb_store"]
        first, second = store.search_resumes("", limit=2, sort="name")
        for i in range(19):                                  # the first resume already has one tag from above
            store.add_tag(first.id, f"Limit {i:02}")
        store.add_tag(second.id, "Zz last")
        npg.goto(base + "/recruiter/?sort=name")
        npg.click(".rec-filters summary")
        for box in npg.locator("input[name=tag]").all()[:20]:
            box.check()
        npg.click("text=Apply")
        check(npg.locator(".rec-name").all_inner_texts() == [first.candidate_name], "20 ticked tags are all applied")
        npg.click(".rec-filters summary")
        npg.check("input[value='Zz last']")
        npg.click("text=Apply")
        npg.wait_for_selector("[role=alert]")
        width = npg.evaluate("document.documentElement.scrollWidth")
        check("at most 20 tags" in npg.inner_text("[role=alert]") and npg.locator("input[name=tag]:checked").count() == 21
              and npg.locator(".rec-name").count() == 0 and width <= 320,
              f"21 ticked tags are refused with a reason, still ticked (page width {width})")
        # Shortlist: create, add from the profile, open the profile from the list.
        fits = "document.documentElement.scrollWidth <= 320"
        npg.goto(base + "/recruiter/shortlists")
        npg.fill("#name", "S" * 80)
        npg.click("text=Create")
        npg.wait_for_selector("text=This shortlist is empty")
        for r in (first, second):
            npg.goto(base + f"/recruiter/resumes/{r.id}")
            npg.click("#shortlists button[type=submit]")
            npg.wait_for_selector("#shortlists .rec-tag-list")
        npg.click("#shortlists .rec-tag-list a")
        npg.wait_for_selector(".resume-row")
        check(npg.locator(".resume-row").count() == 2 and npg.evaluate(fits), "a shortlist with two candidates fits a 320 px screen")
        # Comparison from the ticks, on a phone and on a desktop screen.
        for box in npg.locator(".resume-row input[name=compare]").all():
            box.check()
        npg.click("#compare-form button")
        npg.wait_for_selector(".cmp")
        cells = [c.bounding_box() for c in npg.locator(".cmp tbody tr").first.locator("td").all()]
        check(npg.locator(".cmp-who").first.is_visible() and npg.evaluate(fits) and cells[0]["y"] == cells[1]["y"]
              and cells[1]["x"] + cells[1]["width"] <= 320, "two candidates are side by side on a 320 px screen")
        npg.goto(base + "/recruiter/?sort=name")
        ids = npg.locator(".resume-row input[name=compare]").evaluate_all("b => b.slice(0, 5).map(x => x.value)")
        npg.goto(base + "/recruiter/compare?" + "&".join("compare=" + i for i in ids))
        check(npg.locator(".cmp").count() == 0 and npg.evaluate(fits), "five candidates in the address are refused with a reason")
        npg.locator("a.rec-tag-x").last.click()
        npg.wait_for_selector(".cmp")
        pg.goto(npg.url)
        tops = {round(h.bounding_box()["y"]) for h in pg.locator(".cmp thead th").all()}
        check(len(tops) == 1 and pg.locator(".cmp thead th").count() == 5 and pg.evaluate("document.documentElement.scrollWidth <= 1280"),
              "after removing one, four candidates are side by side on a desktop screen")
        pg.locator(".cmp-links a", has_text="View resume").first.click()
        pg.wait_for_selector("#resume-heading")
        check("/recruiter/resumes/" in pg.url and not errors, f"the comparison opens the resume viewer {errors[:2]}")
        plain = browser.new_context(java_script_enabled=False)
        switch_role(plain, base, "recruiter")
        ppg = plain.new_page()
        ppg.goto(pg.url)
        check(not ppg.locator(".rec-tabs").is_visible() and ppg.locator("#panel-text").is_visible()
              and pg.locator(".rec-tabs").is_visible(), "profile tabs show only with JavaScript; without it the resume text is still there")
        # Picks keep the order they were ticked in, across pages, shortlists, profiles and back; filters stay too.
        for i in range(60):
            store.add_resume(Resume(candidate_name=f"Fixture {i:03}", headline="Engineer", location="Port", id=f"fx{i:03}",
                                    text="Engineer\nEducation: BSc Example College\nSkills: Python, Docker"))
        origin = store.add_shortlist("Order check")
        store.add_to_shortlist(origin.id, "fx020")
        filters = "q=Engineer&location=Port&sort=name"

        def picks(p):
            return parse_qs(urlsplit(p.url).query).get("compare")

        def compare_ticked(p):
            with p.expect_navigation():
                p.click("#compare-form button")

        def follow(p, selector):
            with p.expect_navigation():
                p.locator(selector).first.click()

        for p, label in ((pg, "1280 px"), (npg, "320 px")):
            p.goto(f"{base}/recruiter/?{filters}")
            for name in ("Fixture 001", "Fixture 004", "Fixture 002"):
                p.get_by_label(f"Compare {name}", exact=True).press("Space")
            p.get_by_label("Compare Fixture 001", exact=True).uncheck()
            p.get_by_label("Compare Fixture 001", exact=True).check()
            p.get_by_label("Compare Fixture 002", exact=True).uncheck()
            compare_ticked(p)
            shown = p.locator(".cmp thead .rec-name").all_inner_texts()
            check(picks(p) == ["fx004", "fx001"] and shown == ["Fixture 004", "Fixture 001"], f"{label}: picks follow the ticking order {shown}")
            follow(p, "text=Back to library")
            follow(p, "a[rel=next]")
            p.get_by_label("Compare Fixture 055", exact=True).check()
            compare_ticked(p)
            follow(p, "text=Back to library")
            page2 = "Page 2" in p.inner_text(".rec-pager")
            check(picks(p) == ["fx004", "fx001", "fx055"] and page2, f"{label}: picks from two pages, back on filtered page 2")
            follow(p, ".sidebar a[title=Shortlists]")
            follow(p, ".rec-shortlists a:has-text('Order check')")
            p.get_by_label("Compare Fixture 020", exact=True).check()
            compare_ticked(p)
            follow(p, ".cmp thead .rec-name")
            follow(p, "text=View comparison")
            order = picks(p)
            follow(p, "text=Back to shortlist")
            kept = p.locator(".tray-slot").count() == 4 and p.locator("input[name=compare]:checked").count() == 1 and urlsplit(p.url).path.endswith(origin.id)
            follow(p, ".sidebar a[title=Library]")
            check(order == picks(p) == ["fx004", "fx001", "fx055", "fx020"] and kept and "Page 2" in p.inner_text(".rec-pager")
                  and all(part in p.url for part in filters.split("&")),
                  f"{label}: shortlist, profile and comparison keep picks, order, filters and page")
            follow(p, "#compare-form button")
            cell = p.locator(".cmp tr", has_text="Approximate excerpt").inner_text()
            fits_now = p.evaluate("document.documentElement.scrollWidth <= innerWidth")
            check("BSc Example College" in cell and "Skills:" not in cell and "Check resume" in cell and fits_now,
                  f"{label}: education excerpt is labelled, ends at the next section and fits")
        # Ticks alone, without pressing Compare: nothing that leaves the page may lose them, and the tray always tells.
        listed = lambda p: p.locator(".tray-name").all_inner_texts()
        for p, label in ((pg, "1280 px"), (npg, "320 px")):
            start = f"{base}/recruiter/?{filters}"
            leave = {"next page": "a[rel=next]", "search": ".rec-search-row button", "a profile and back": ".pick-list .rec-name",
                     "shortlists and back": ".sidebar a[title=Shortlists]", "renaming a shortlist": None, "reload": None}
            lost = []
            for how, selector in leave.items():
                p.goto(start)
                if how == "renaming a shortlist":
                    p.goto(f"{base}/recruiter/shortlists/{origin.id}?compare=fx009")
                    p.get_by_label("Compare Fixture 020", exact=True).check()
                    p.click("summary:has-text('Rename')")
                    follow(p, "text=Save name")
                    if picks(p) != ["fx009", "fx020"]:
                        lost.append(how)
                    continue
                for name in ("Fixture 007", "Fixture 003"):
                    p.get_by_label(f"Compare {name}", exact=True).check()
                if how == "reload":
                    p.reload()
                else:
                    follow(p, selector)
                if "and back" in how:
                    follow(p, "text=Back to library" if "profile" in how else ".sidebar a[title=Library]")
                if picks(p) != ["fx007", "fx003"] or listed(p) != ["Fixture 007", "Fixture 003"]:
                    lost.append(how)
            check(not lost, f"{label}: ticks not yet compared survive paging, searching, profiles, shortlists, a form and a reload {lost}")
            # The limit is said at the fifth tick, and the count, the slots and the button follow every change.
            p.goto(start)
            compare = p.locator("#compare-form button")
            said, height = lambda: p.inner_text(".tray-status"), p.locator(".tray").bounding_box()["height"]
            ok = "0 of 4 selected" in said() and compare.is_disabled()
            for i in range(4):
                p.get_by_label(f"Compare Fixture 00{i}", exact=True).check()
                ok = ok and f"{i + 1} of 4 selected" in said() and compare.is_enabled() == (i > 0)
            ok = ok and p.locator(".tray").bounding_box()["height"] == height
            fifth = p.get_by_label("Compare Fixture 004", exact=True)
            fifth.focus()
            p.keyboard.press("Space")
            check(ok and not fifth.is_checked() and "4 is the most. Remove one to add Fixture 004." in said() and len(listed(p)) == 4
                  and picks(p) == ["fx000", "fx001", "fx002", "fx003"] and p.evaluate("document.documentElement.scrollWidth <= innerWidth"),
                  f"{label}: the tray counts, keeps its height and says why a fifth candidate is not added")
            # Removing with the keyboard: the tick goes too, and focus stays in the tray.
            p.get_by_label("Remove Fixture 001 from the selection", exact=True).focus()
            p.keyboard.press("Enter")
            focus = p.evaluate("document.activeElement.getAttribute('aria-label')")
            gone = not p.get_by_label("Compare Fixture 001", exact=True).is_checked()
            p.locator(".tray-clear").focus()
            p.keyboard.press("Enter")
            check(gone and focus == "Remove Fixture 002 from the selection" and picks(p) is None and "0 of 4 selected" in said()
                  and p.locator("input[name=compare]:checked").count() == 0 and p.evaluate("document.activeElement.className") == "tray-status",
                  f"{label}: candidates are removed from the tray with the keyboard ({focus})")
            # The reason for refusing a fifth can be read to its end, and every slot is numbered and easy to hit.
            p.goto(start + "&" + "&".join(f"compare=fx00{i}" for i in range(4)))
            p.evaluate("() => { document.querySelector('.resume-row:nth-child(5) .rec-name').textContent = 'Jordan Mbeki-Larsen'; }")
            p.locator(".resume-row:nth-child(5) input[name=compare]").press("Space")
            cut = p.evaluate("(h => h.scrollHeight > h.clientHeight || !h.textContent.includes('add Jordan Mbeki-Larsen.'))(document.querySelector('[data-hint]'))")
            small = p.evaluate("""() => [...document.querySelectorAll('.tray-slot')].filter(s => {
              const r = s.getBoundingClientRect(), x = s.querySelector('.tray-x'), at = d => document.elementFromPoint(r.right - d, r.top + r.height / 2).closest('.tray-x');
              return getComputedStyle(s, '::before').display === 'none' || at(3) !== x || at(38) !== x; }).length""")
            check(not cut and not small, f"{label}: a refused fifth is explained in full, and slots are numbered with targets of 38 px or more {[cut, small]}")
            # Choosing an order with the arrow keys doesn't leave the page; "Sort" and removing a filter keep the ticks.
            p.goto(start)
            for name in ("Fixture 007", "Fixture 003"):
                p.get_by_label(f"Compare {name}", exact=True).check()
            at = p.url
            p.locator("#sort").focus()
            p.locator("#sort").select_option("oldest")
            p.wait_for_timeout(200)
            stayed = p.url == at
            follow(p, ".result-sort button")
            sorted_ok = "sort=oldest" in p.url and "location=Port" in p.url and picks(p) == ["fx007", "fx003"]
            follow(p, ".applied a:has-text('Location: Port')")
            check(stayed and sorted_ok and "location" not in p.url and "sort=oldest" in p.url and picks(p) == ["fx007", "fx003"],
                  f"{label}: sorting and removing a filter keep the ticks, and choosing an order doesn't leave the page")
            # Removing from the list is not removing from the selection; both are said, and messages don't fade in.
            store.add_to_shortlist(origin.id, "fx021")
            p.goto(f"{base}/recruiter/shortlists/{origin.id}?compare=fx021")
            with p.expect_navigation():
                p.get_by_role("button", name="Remove from list Fixture 021", exact=True).click()
            fades = p.evaluate("document.getAnimations().some(a => a.effect.getKeyframes().some(k => 'opacity' in k))")
            check("Removed from this shortlist" in p.inner_text(".flash") and not fades and picks(p) == ["fx021"] and listed(p) == ["Fixture 021"]
                  and store.get_shortlist(origin.id).resume_ids == ["fx020"], f"{label}: removing from a shortlist says so at once and keeps the selection")
            # Focus moving up the list is never behind the tray.
            p.goto(start)
            p.get_by_label("Compare Fixture 030", exact=True).focus()
            hidden = []
            for _ in range(40):
                p.keyboard.press("Shift+Tab")
                box, bar = p.evaluate("[document.activeElement, document.querySelector('.tray')].map(e => e.getBoundingClientRect().toJSON())")
                if box["top"] < bar["bottom"]:
                    hidden.append(p.evaluate("document.activeElement.outerHTML.slice(0, 60)"))
            check(not hidden, f"{label}: focus is never behind the tray {hidden[:2]}")
        ppg.goto(f"{base}/recruiter/?{filters}&compare=fx055")
        for name in ("Fixture 004", "Fixture 001"):
            ppg.get_by_label(f"Compare {name}", exact=True).check()
        follow(ppg, "#compare-form button")
        check(sorted(picks(ppg)) == ["fx001", "fx004", "fx055"], "without JavaScript the ticks are compared too")
        check(not errors, f"no console errors in the comparison workflow {errors[:2]}")
        # Phase 9A.4: nothing that removes candidates lies over words, and names have room to be typed on a phone.
        for w, name in [(w, name) for w in (320, 360, 390, 480, 600, 601, 820, 1000, 1001, 1280)
                        for name in ("Rukmini Balasubramanian-Thorne", "Rukmini Balasubramanian-Thorne-Montgomery")]:
            npg.set_viewport_size({"width": w, "height": 700})
            npg.goto(start + "&" + "&".join(f"compare=fx00{i}" for i in range(4)))
            npg.evaluate("name => { document.querySelector('[data-hint]').textContent = `4 is the most. Remove one to add ${name}.`; }", name)
            wrong = npg.evaluate("""() => { const box = e => e.getBoundingClientRect(), clear = document.querySelector(".tray-clear"), words = document.createRange(), out = [];
              for (const e of [document.querySelector(".tray-status strong"), document.querySelector("[data-hint]")]) { words.selectNodeContents(e);
                for (const r of words.getClientRects()) for (const c of document.querySelectorAll(".tray-clear, .tray .btn, .tray-x")) { const b = box(c);
                  if (r.left < b.right - 1 && r.right > b.left + 1 && r.top < b.bottom - 1 && r.bottom > b.top + 1) out.push(e.className + " under " + c.className); } }
              const c = box(clear), b = box(document.querySelector(".tray .btn")), h = document.querySelector("[data-hint]");
              if (c.height < 44 || b.height < 44) out.push("small"); if (c.right > b.left - 8 || words.selectNodeContents(document.querySelector(".tray-status strong")) || words.getBoundingClientRect().right > c.left - 8) out.push("no gap"); if (h.scrollHeight > h.clientHeight + 1) out.push("cut");
              return out; }""")
            check(not wrong, f"{w} px, a name of {len(name)} letters: the tray's buttons are 44 px high and lie over no words {wrong}")
        npg.set_viewport_size({"width": 320, "height": 700})
        npg.goto(f"{base}/recruiter/shortlists/{origin.id}")
        npg.click("summary:has-text('Rename')")
        field = npg.locator(".manage input[name=name]").bounding_box()["width"]
        check(field >= 200, f"a shortlist's name has room at 320 px ({field:.0f} px)")

        # Profiles from other lines of work: order, readable text, the phone's choice, and the file fetched only when it is looked at.
        people = {}
        for file, (name, email, body) in RESUMES.items():
            fields = extract_fields(body, name=name)
            people[file] = store.add_resume(Resume(name, body, email=email, headline=fields.headline, location=fields.location, skills=fields.skills,
                                                   years_experience=fields.years_experience), StoredFile("cv.pdf", "application/pdf", make_pdf(body)))
        faults = []
        for w in (320, 390, 820, 1280, 1440):
            wctx = browser.new_context(viewport={"width": w, "height": 800})
            switch_role(wctx, base, "recruiter")
            tab = wctx.new_page()
            tab.on("pageerror", lambda e: faults.append(str(e)))
            fetched = []
            tab.on("request", lambda r: r.url.endswith("/file") and fetched.append(r.url))
            for file in ("nurse.pdf", "teacher.docx"):
                tab.goto(f"{base}/recruiter/resumes/{people[file].id}?q=care")
                phone = w <= 600
                if tab.locator("#tab-text").get_attribute("aria-selected") != str(phone).lower() or phone == bool(fetched):
                    faults.append(f"{w} {file}: first tab, file fetched {fetched}")
                tab.click("#tab-doc")
                tab.locator(".rec-page").first.wait_for()
                tab.click("#tab-text")
                fetched.clear()
                line = tab.evaluate("Math.max(...[...document.querySelectorAll('.rec-text-body')].map(e => e.clientWidth / parseFloat(getComputedStyle(e).fontSize)))")
                order = tab.evaluate("['qualifications', 'contact', 'resume', 'notes'].map(i => document.getElementById(i)).every((e, i, a) => !i || a[i - 1].compareDocumentPosition(e) & 4)")
                if tab.locator(".rec-text h3").count() < 5 or not tab.locator(".rec-text mark").count() or line > 45 or not order or tab.evaluate("document.documentElement.scrollWidth") > w:
                    faults.append(f"{w} {file}: text {line}")
            wctx.close()
        check(not faults, f"profiles of a nurse and a teacher read well and fit at 320 to 1440 px; phones start with the text {faults[:3]}")

        # Results: what is missing first, the form out of the way, profiles in a new tab, and the same without scripts.
        faults = []
        for title, tab in (("Finance manager", pg), ("ICU charge nurse", npg), ("Finance manager", ppg)):
            tab.goto(base + "/recruiter/match/")
            tab.fill("#job_text", JOBS[title])
            with tab.expect_navigation():
                tab.click("text=Find top candidates")
            card = tab.locator(".match-card").nth(1)
            groups = card.locator(".reasons-title").all_inner_texts()
            if tab.locator("#job_text").is_visible() or groups != [g for g in ("Missing", "Partly met", "Met") if g in groups] or card.locator("h3 a").get_attribute("target") != "_blank":
                faults.append(f"{title}: {groups}")
            tab.click("summary:has-text('Change the job description')")
            if not tab.input_value("#job_text").strip().startswith(JOBS[title].strip()[:20]) or tab.evaluate("document.documentElement.scrollWidth > innerWidth"):
                faults.append(f"{title}: form")
        check(not faults and not errors, f"results put the candidates first and the job description one press away, also without JavaScript {faults} {errors[:2]}")
        for r in people.values():
            store.delete_resume(r.id)
        # The results page (cards, score groups), not only the empty form.
        npg.goto(base + "/recruiter/match/")
        npg.fill("#job_text", "Backend Engineer\nMust have: Python, Docker. 3+ years of experience.")
        with npg.expect_navigation():
            npg.click("button[type=submit]")
        npg.wait_for_timeout(600)
        width = npg.evaluate("document.documentElement.scrollWidth")
        cards = npg.locator(".match-card").count()
        check(cards > 0 and width <= 320, f"job match results ({cards} cards) fit a 320 px screen (page width {width})")

        # Save a job, match with it, keep the result, then delete it, all at 320 px.
        npg.set_viewport_size({"width": 320, "height": 700})
        saved_errors = []
        npg.on("pageerror", lambda e: saved_errors.append(str(e)))
        widths = {}

        def measure(where):
            widths[where] = npg.evaluate("document.documentElement.scrollWidth")

        def go(selector):
            with npg.expect_navigation():        # until the new page and its styles have loaded
                npg.click(selector)
        npg.goto(base + "/recruiter/match/")
        go(".match-nav a:has-text('Saved jobs')")
        go("text=Add the first job")
        npg.fill("#title", "Backend" * 15)
        npg.fill("#description", "Backend Engineer\nMust have: Python, Docker\n" + "w" * 120)
        measure("form")
        go("text=Save job")
        measure("job")
        go("text=Match with this job")
        filled = npg.input_value("#job_text")
        go("text=Find top candidates")
        measure("current")
        shown = npg.locator(".match-score > strong").all_inner_texts()
        go("text=Save this result")
        measure("saved")
        same = shown and shown == npg.locator(".match-score > strong").all_inner_texts() and "not a current ranking" in npg.inner_text(".match-past")
        # Feedback on that result by keyboard, then the analytics page.
        npg.focus("#feedback-1 input[value=appropriate]")
        npg.keyboard.press("ArrowDown")
        with npg.expect_navigation():
            npg.keyboard.press("Enter")
        given = npg.inner_text("#feedback-1 fieldset p")
        in_view = npg.locator(".match-card").first.locator(".match-rank").evaluate("e => { const r = e.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight }")
        measure("feedback")
        go(".match-nav a:has-text('Analytics')")
        measure("analytics")
        tiles = npg.locator(".match-tiles strong").all_inner_texts()
        check(given.startswith("Overrated") and in_view and tiles == ["1", "1", "1", "20%"], f"feedback is given by keyboard and counted {tiles}")
        wide = []
        for w in (320, 375, 768, 1024, 1440):
            npg.set_viewport_size({"width": w, "height": 700})
            wide += [w] if npg.evaluate("document.documentElement.scrollWidth") > w else []
        check(not wide, f"the analytics page fits 320 to 1440 px (too wide at: {wide})")
        npg.set_viewport_size({"width": 320, "height": 700})
        npg.goto(base + "/recruiter/match/jobs")
        measure("jobs")
        go(".match-nav a:has-text('History')")
        measure("history")
        check(filled.startswith("Backend Engineer") and same, f"a saved job is matched and its result saved as shown {shown}")
        npg.click(".rec-name")
        npg.click("text=Delete saved result")
        npg.click("text=Yes, delete result")
        npg.wait_for_url("**/history")
        check("No saved results yet" in npg.inner_text("main") and not saved_errors, f"a saved result is deleted, no page errors {saved_errors[:2]}")
        check(max(widths.values()) <= 320, f"saved job and history pages fit a 320 px screen {widths}")

        # Long unbroken names, emails, headlines and file names wrap instead of widening the page.
        def overflows(tab):
            over = []
            for w in (320, 375, 768, 1024):
                tab.set_viewport_size({"width": w, "height": 700})
                over += [w] if tab.evaluate("document.documentElement.scrollWidth") > w else []
            return over
        page.goto(base + "/upload/")
        page.set_input_files("#resume", files={"name": "f" * 120 + ".pdf", "mimeType": octet,
                                               "buffer": make_pdf(TEXT.replace("Vera", "Lena").replace("9999", "5555"))})
        page.fill("#name", "Longname" * 10)
        page.fill("#email", "longmail" * 7 + "@" + "example" * 5 + ".com")
        page.fill("#headline", "Headline" * 12)
        page.click("button[type=submit]")
        page.wait_for_url("**/upload/done")
        wide = {"confirmation": overflows(page)}
        npg.goto(base + "/recruiter/")
        wide["library"] = overflows(npg)
        npg.locator(".rec-name", has_text="Longname").click()
        npg.wait_for_url("**/recruiter/resumes/**")
        wide["profile"] = overflows(npg)
        npg.locator(".rec-delete summary").click()
        npg.locator(".rec-delete button[type=submit]").click()
        npg.locator(".flash-success", has_text="Deleted the resume.").wait_for()
        wide["deleted message"] = overflows(npg)
        check(not any(wide.values()), f"long names and file names fit at 320 to 1024 px (too wide at: {wide})")
        # Limits that are not whole megabytes are compared byte for byte.
        usual = {key: app.config[key] for key in ("MAX_CONTENT_LENGTH", "BATCH_MAX_BYTES")}
        cap, batch = 100 * 1024, 250 * 1024
        app.config.update(MAX_CONTENT_LENGTH=cap, BATCH_MAX_BYTES=batch)
        small = browser.new_context()
        switch_role(small, base, "uploader")
        page = small.new_page()

        def chosen(field, *sizes):
            page.set_input_files(field, files=[{"name": f"s{i}.pdf", "mimeType": octet, "buffer": b"x" * n} for i, n in enumerate(sizes)])
            return page.evaluate(f"document.querySelector('{field}').checkValidity()"), page.inner_text(field + "-chosen")

        page.goto(base + "/upload/")
        said = [chosen("#resume", cap), chosen("#resume", cap - 1)]
        check([ok for ok, _ in said] == [False, True] and "under 100 KB" in said[0][1],
              f"a single file of exactly the limit is stopped, one byte less is not {said}")
        page.set_input_files("#resume", files={"name": "sam.pdf", "mimeType": octet, "buffer": b"not a pdf"})
        page.fill("#name", "Sam Small")
        page.fill("#email", "sam@example.com")
        with page.expect_navigation():
            page.click("main button[type=submit]")
        described = "document.getElementById('resume').getAttribute('aria-describedby').split(' ')"
        before = page.evaluate(described)
        page.set_input_files("#resume", files={"name": "sam.pdf", "mimeType": octet, "buffer": make_pdf(TEXT.replace("Vera", "Sam"))})
        after = page.evaluate(described)
        check("resume-problem" in before and after == ["resume-hint", "resume-chosen"]
              and all(page.locator("#" + i).count() == 1 for i in after),
              f"a new choice leaves no reference to the server's message that went {before} {after}")
        page.click("main button[type=submit]")
        page.wait_for_url("**/upload/done")
        check(True, "a small PDF is uploaded under a limit below 1 MB")
        page.goto(base + "/upload/bulk")
        said = [chosen("#resumes", cap), chosen("#resumes", cap + 1),
                chosen("#resumes", cap, cap, batch - 2 * cap - 1), chosen("#resumes", cap, cap, batch - 2 * cap)]
        check([ok for ok, _ in said] == [True, False, True, False] and "over 100 KB" in said[1][1] and "under 250 KB" in said[3][1],
              f"bulk file and batch limits are exact {said}")
        small.close()
        app.config.update(usual)

        browser.close()
    server.shutdown()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
