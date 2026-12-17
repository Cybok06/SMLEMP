from pathlib import Path
from threading import Thread

import pytest
from werkzeug.serving import make_server

from test_agent_audit_worksheet import worksheet_flow

playwright = pytest.importorskip('playwright.sync_api')


def test_new_tab_entry_save_history_and_mobile(worksheet_flow):
    client, database, _, agent, _ = worksheet_flow
    server = make_server('127.0.0.1', 0, client.application, threaded=True)
    Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}'
    artifacts = Path(__file__).resolve().parents[1] / '.test-tools'
    artifacts.mkdir(exist_ok=True)
    errors, downloads = [], []
    try:
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch(headless=True, channel='msedge')
            context = browser.new_context(viewport={'width': 1500, 'height': 1000})
            context.add_init_script('window.bootstrap={Modal:class {show(){} hide(){}},Tooltip:class {}};')
            context.route('https://**', lambda route: route.abort())
            page = context.new_page(); page.set_default_timeout(10000)
            page.goto(base + '/_signin/admin'); page.goto(base + '/executive/auditing')
            page.locator('#stmtAgent').select_option(agent)
            with page.expect_popup() as popup:
                page.get_by_role('button', name='Start Audit').click()
            worksheet = popup.value; worksheet.set_default_timeout(10000)
            worksheet.on('pageerror', lambda error: errors.append(str(error)))
            worksheet.on('download', lambda download: downloads.append(download.suggested_filename))
            worksheet.wait_for_load_state('networkidle')
            playwright.expect(worksheet).to_have_url(base + '/executive/auditing/statement/table?agent_id=' + agent + '&range=all_time')
            assert page.url == base + '/executive/auditing'
            worksheet.get_by_role('spinbutton', name='Card amount for Ama Customer, Television, product 1').fill('1000.00')
            worksheet.get_by_role('textbox', name='Remarks for Ama Customer, Television, product 1').fill('Checked physical card and receipts.')
            playwright.expect(worksheet.locator('#atDifference')).to_have_text('GHS 100.00')
            worksheet.get_by_role('button', name='Completed cards').click()
            worksheet.get_by_role('textbox', name='Remarks for Ama Customer, Blender, product 2').fill('Customer absent; card not available.')
            worksheet.screenshot(path=str(artifacts / 'agent-audit-table-desktop.png'), full_page=True)
            worksheet.set_viewport_size({'width': 390, 'height': 844})
            assert worksheet.evaluate('document.documentElement.scrollWidth <= innerWidth')
            worksheet.screenshot(path=str(artifacts / 'agent-audit-table-mobile.png'), full_page=True)
            playwright.expect(worksheet.locator('#atSave')).to_have_text('All changes saved')
            playwright.expect(worksheet.locator('#atMessage')).to_contain_text('saved automatically')
            playwright.expect(page.locator('#savedAudits')).to_contain_text('Audit Admin')
            playwright.expect(page.locator('#savedAudits')).to_contain_text('Agent One')
            assert page.get_by_role('button', name='Export PDF').count() == 0
            with page.expect_popup() as saved_popup:
                page.locator('#savedAudits').get_by_role('link', name='Open Audit').click()
            saved_page=saved_popup.value
            playwright.expect(saved_page.locator('main')).to_contain_text('Checked physical card and receipts.')
            saved_page.close()
            assert database.agent_card_audit_logs.count_documents({}) == 1
            log = database.agent_card_audit_logs.find_one({})
            assert log['row_count'] == 2 and log['audited_count'] == 1
            assert log['difference_cents'] == 10000
            worksheet.get_by_role('button', name='Ongoing cards').click()
            worksheet.get_by_role('spinbutton', name='Card amount for Ama Customer, Television, product 1').fill('1010')
            playwright.expect(worksheet.locator('#atSave')).to_have_text('All changes saved')
            assert database.agent_card_audit_logs.find_one({})['rows'][0]['card_cents'] == 101000
            history = context.new_page()
            history.goto(base + f'/executive/auditing/customer/{log["rows"][0]["customer_id"]}/audits')
            playwright.expect(history.locator('body')).to_contain_text('Audit Admin')
            playwright.expect(history.locator('body')).to_contain_text('1,010.00')
            history.close()
            worksheet.get_by_role('link', name='View saved audit log').click()
            playwright.expect(worksheet.get_by_text('Audit Admin / Admin', exact=True)).to_be_visible()
            playwright.expect(worksheet.locator('main')).to_contain_text('Customer absent; card not available.')
            assert worksheet.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert not downloads and not errors
            browser.close()
    finally:
        server.shutdown()
