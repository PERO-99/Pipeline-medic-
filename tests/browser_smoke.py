import os

from playwright.sync_api import sync_playwright

with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None,
                                 args=["--no-sandbox"])
    for width in [390, 1280]:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.goto(os.getenv("BASE_URL", "http://127.0.0.1:8000"))
        page.get_by_role("heading", name="Fix a broken sales import").wait_for()
        page.get_by_role("button", name="Run sample repair").click()
        page.locator("#resultHeading").wait_for()
        assert page.locator("#resultHeading").evaluate("(e) => document.activeElement === e")
        page.get_by_text("13/13 applicable checks passed · 1 not applicable", exact=True).wait_for()
        page.get_by_text("N/A", exact=True).first.wait_for()
        page.get_by_text("4 duplicate rows removed, 1 ID corrected", exact=True).wait_for()
        page.get_by_role("button", name="Download regression test for this repository").wait_for()
        page.get_by_role("button", name="Approve export").click()
        assert page.get_by_role("button", name="Revoke approval").evaluate("(e) => document.activeElement === e")
        assert page.get_by_role("button", name="Download repaired CSV").is_enabled()
        page.get_by_role("button", name="Revoke approval").click()
        assert not page.get_by_role("button", name="Download repaired CSV").is_enabled()
        page.locator("label.profile").filter(has_text="Amount mismatch").click()
        page.get_by_role("button", name="Run sample repair").click()
        page.get_by_text("REJECTED", exact=True).first.wait_for()
        page.get_by_text("Export blocked: amount mismatch on TX-4103.", exact=True).wait_for()
        assert not page.get_by_role("button", name="Approve export").is_enabled()
        assert not page.get_by_role("button", name="Download repaired CSV").is_enabled()
        page.locator("#uploadBox summary").click()
        page.locator("#file_source").set_input_files({"name": "orders.csv", "mimeType": "text/csv", "buffer": b"id,amount\nA1,100\n"})
        page.get_by_role("button", name="Run sample repair").click()
        page.get_by_text("orders.csv", exact=False).first.wait_for()
        page.get_by_role("button", name="Methodology").click()
        page.get_by_role("heading", name="Methodology").wait_for()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.close()
    browser.close()
    print("Passed Chromium journeys on two viewport sizes including keyboard activation, result focus and overflow.")
