from pathlib import Path
from threading import Thread

import pytest
from werkzeug.serving import make_server

from test_customer_payment_progress import profile_flow

playwright = pytest.importorskip('playwright.sync_api')


def test_payment_bar_displays_and_refreshes_on_desktop_and_phone(profile_flow):
    app, database, customer_id, _ = profile_flow
    server = make_server('127.0.0.1', 0, app, threaded=True)
    Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}'
    try:
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch(headless=True, channel='msedge')
            page = browser.new_page(viewport={'width': 1280, 'height': 900})
            page.goto(base + '/test/signin/manager')
            page.goto(base + '/products/' + str(customer_id))
            bar = page.locator('.customer-payment-progress').first
            playwright.expect(bar).to_contain_text('40%')
            playwright.expect(bar).to_contain_text('GHS 400.00 paid of GHS 1,000.00')
            playwright.expect(page.get_by_role('progressbar', name='Time progress for Fridge', exact=True)).to_have_attribute('aria-valuenow', '100')
            for width in (1280, 390):
                page.set_viewport_size({'width': width, 'height': 900})
                track = bar.get_by_role('progressbar')
                fraction = track.locator('div').evaluate('(fill) => fill.getBoundingClientRect().width / fill.parentElement.getBoundingClientRect().width')
                assert fraction == pytest.approx(.4, abs=.005)
                assert track.bounding_box()['x'] + track.bounding_box()['width'] <= width
            artifact = Path(__file__).resolve().parents[1] / '.test-tools/customer-payment-progress.png'
            artifact.parent.mkdir(exist_ok=True)
            bar.screenshot(path=str(artifact))
            database.payments.update_one({'payment_type': 'PRODUCT'}, {'$set': {'amount': 900}})
            page.reload()
            playwright.expect(page.locator('.customer-payment-progress').first).to_contain_text('80%')
            playwright.expect(page.locator('.customer-payment-progress').nth(1)).to_contain_text('75%')
            browser.close()
    finally:
        server.shutdown()
