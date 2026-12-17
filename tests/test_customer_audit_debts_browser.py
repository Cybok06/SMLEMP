import re
from threading import Thread

import pytest
from werkzeug.serving import make_server

from test_agent_audit_worksheet import worksheet_flow

playwright = pytest.importorskip('playwright.sync_api')


def test_select2_search_link_and_customer_history(worksheet_flow):
    client, database, _, agent, customer = worksheet_flow
    server = make_server('127.0.0.1', 0, client.application, threaded=True)
    Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}'
    errors = []
    try:
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch(headless=True, channel='msedge')
            context = browser.new_context(viewport={'width': 1440, 'height': 1000})
            context.route('https://**', lambda route: route.abort())
            page = context.new_page(); page.set_default_timeout(10000)
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(base + '/_signin/admin'); page.goto(base + '/executive/auditing')
            page.wait_for_function("!!window.jQuery && !!$('#auditCustomer').data('select2')")
            # Bootstrap is external; expose the modal to test the locally bundled Select2 widget.
            page.evaluate("document.getElementById('auditModal').style.display='block'")
            page.evaluate("$('#subjectRole').val('agent').trigger('change')")
            page.evaluate("agent=>$('#subjectUser').val(agent).trigger('change')", agent)
            page.locator('#auditIssueType').select_option("Customer's Debt")
            playwright.expect(page.locator('#auditCustomerField')).to_be_visible()
            page.evaluate("$('#auditCustomer').select2('open')")
            page.locator('.select2-search__field:visible').fill('Ama')
            page.locator('.select2-results__option').filter(has_text='Ama Customer / 0241234567').click()
            assert page.locator('#auditCustomer').input_value() == customer
            page.locator('#auditModal input[name="description"]').fill('Missing customer collection')
            page.locator('#amountLost').fill('1000')
            page.locator('#amountPaid').fill('200')
            page.locator('#recordBtn').click()
            page.wait_for_url(re.compile(re.escape(base) + r'/executive/auditing/?$'))
            debt = database.executive_audits.find_one({})
            assert debt and debt['customer_id'] == customer and debt['amount_left'] == 800
            page.goto(base + f'/executive/auditing/customer/{customer}/audits')
            playwright.expect(page.locator('body')).to_contain_text('Customer-linked agent debts')
            playwright.expect(page.locator('body')).to_contain_text('200.00')
            playwright.expect(page.locator('body')).to_contain_text('Audit Admin')
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
