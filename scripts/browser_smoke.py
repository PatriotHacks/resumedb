"""Browser smoke test: the document viewer (PDF.js and docx-preview) and narrow-screen layout.

Starts the app on a free local port with a throwaway data folder, uploads a fake PDF and a
fake Word file through the uploader page, opens each from the library, and checks that
the pages draw, nothing errors in the console, and no page scrolls sideways at 320 px.

    pip install -r requirements-dev.txt playwright && playwright install chromium
    python scripts/browser_smoke.py            # PW_CHANNEL=chrome to use installed Chrome
"""
import io
import logging
import os
import re
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from playwright.sync_api import sync_playwright  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

from app import create_app  # noqa: E402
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
        pg.goto(base + "/recruiter/")
        pg.locator(".rec-name", has_text="Wade Viewer").click()
        pg.wait_for_timeout(2000)
        check("Wade Viewer" in pg.frame_locator("iframe.rec-docx-frame").locator("body").inner_text(), "Word file is rendered")
        check(not errors, f"no console errors {errors[:2]}")

        narrow = browser.new_context(viewport={"width": 320, "height": 700}, has_touch=True)
        switch_role(narrow, base, "admin")
        npg = narrow.new_page()
        for path in ("/welcome/", "/recruiter/", "/recruiter/match/", "/recruiter/admin/"):
            npg.goto(base + path)
            npg.wait_for_timeout(400)
            width = npg.evaluate("document.documentElement.scrollWidth")
            check(width <= 320, f"{path} fits a 320 px screen (page width {width})")
        # Filters open, then a resume with a long tag and note.
        npg.goto(base + "/recruiter/?min_years=1&sort=name")
        width = npg.evaluate("document.documentElement.scrollWidth")
        check(npg.locator("#skills").is_visible() and width <= 320, f"library filters fit a 320 px screen (page width {width})")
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
        for box in npg.locator("input[name=tag]").all()[:20]:
            box.check()
        npg.click("text=Apply")
        check(npg.locator(".rec-name").all_inner_texts() == [first.candidate_name], "20 ticked tags are all applied")
        npg.check("input[value='Zz last']")
        npg.click("text=Apply")
        npg.wait_for_selector("[role=alert]")
        width = npg.evaluate("document.documentElement.scrollWidth")
        check("at most 20 tags" in npg.inner_text("[role=alert]") and npg.locator("input[name=tag]:checked").count() == 21
              and npg.locator(".rec-name").count() == 0 and width <= 320,
              f"21 ticked tags are refused with a reason, still ticked (page width {width})")
        # The results page (cards, score groups), not only the empty form.
        npg.goto(base + "/recruiter/match/")
        npg.fill("#job_text", "Backend Engineer\nMust have: Python, Docker. 3+ years of experience.")
        with npg.expect_navigation():
            npg.click("button[type=submit]")
        npg.wait_for_timeout(600)
        width = npg.evaluate("document.documentElement.scrollWidth")
        cards = npg.locator(".match-card").count()
        check(cards > 0 and width <= 320, f"job match results ({cards} cards) fit a 320 px screen (page width {width})")
        browser.close()
    server.shutdown()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
