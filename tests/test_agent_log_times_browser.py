from pathlib import Path
from threading import Thread

from flask import session
import pytest
from werkzeug.serving import make_server

from test_agent_log_times import team_flow
from test_work_time import work_flow

playwright = pytest.importorskip('playwright.sync_api')


def test_manager_report_and_agent_actions_on_desktop_and_mobile(team_flow):
    client, db, _, people, *_ = team_flow
    app = client.application
    @app.get('/_signin/<role>')
    def signin(role):
        session.clear()
        session.update(role=role,user_id=str(people[role]))
        session[role+'_id'] = str(people[role])
        return 'ok'
    server = make_server('127.0.0.1', 0, app, threaded=True)
    Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}'
    artifacts = Path(__file__).resolve().parents[1] / '.test-tools'
    artifacts.mkdir(exist_ok=True)
    errors = []
    try:
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch(headless=True, channel='msedge')
            context = browser.new_context(viewport={'width':1440,'height':1000},timezone_id='America/New_York')
            context.route('https://**',lambda route:route.abort())
            page = context.new_page()
            page.set_default_timeout(10000)
            page.set_default_navigation_timeout(30000)
            page.on('pageerror', lambda error:errors.append(str(error)))
            page.goto(base + '/_signin/manager')
            page.goto(base + '/manager/agent-log-times')
            playwright.expect(page.locator('#altTable')).to_contain_text('Ama Agent')
            playwright.expect(page.locator('#altTable')).not_to_contain_text('Outside Team')
            playwright.expect(page.locator('#altMetrics')).to_contain_text('50.0%')
            page.screenshot(path=str(artifacts/'agent-log-times-desktop.png'),full_page=True)
            page.get_by_role('button',name='Details Ama Agent').click()
            dialog = page.get_by_role('dialog',name='Ama Agent')
            playwright.expect(dialog).to_be_visible()
            playwright.expect(dialog).to_contain_text('08:15 am')
            playwright.expect(dialog).to_contain_text('Location denied')
            playwright.expect(dialog).to_contain_text('6 Oct 2026')
            page.screenshot(path=str(artifacts/'agent-log-times-detail.png'))
            page.keyboard.press('Escape')
            page.get_by_label('Agent',exact=True).select_option(str(people['agent']))
            playwright.expect(page.locator('#altTable')).not_to_contain_text('Yaw Agent')
            page.get_by_label('Show',exact=True).select_option('late')
            page.get_by_role('button',name='Daily logs',exact=True).click()
            playwright.expect(page.locator('#altTable')).to_contain_text('15 min late')
            playwright.expect(page.locator('#altTableCaption')).to_contain_text('1 daily records')
            page.get_by_label('Show',exact=True).select_option('missing')
            playwright.expect(page.locator('#altTable')).to_contain_text('6 Oct 2026')
            playwright.expect(page.locator('#altTable')).not_to_contain_text('5 Oct 2026')
            page.get_by_role('button',name='How metrics work').click()
            playwright.expect(page.get_by_role('dialog',name='Understanding this report')).to_be_visible()
            page.get_by_role('button',name='Close metrics explanation').click()
            page.get_by_label('Find an agent').fill('nobody')
            playwright.expect(page.locator('#altTable')).to_contain_text('No records match')
            page.get_by_label('Find an agent').fill('')
            page.get_by_label('Show',exact=True).select_option('all')
            page.get_by_role('button',name='Agent overview',exact=True).click()
            page.set_viewport_size({'width':390,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
            page.screenshot(path=str(artifacts/'agent-log-times-mobile.png'),full_page=True)
            page.get_by_role('button',name='Details Ama Agent').click()
            playwright.expect(dialog).to_be_visible()
            assert dialog.evaluate('(el)=>el.scrollWidth <= el.clientWidth')
            page.keyboard.press('Escape')
            page.route('**/api/manager/agent-log-times?*',lambda route:route.fulfill(status=503,json={'ok':False,'message':'Attendance temporarily unavailable.'}))
            page.get_by_role('button',name='Refresh report').click()
            playwright.expect(page.locator('#altMessage')).to_have_text('Attendance temporarily unavailable.')
            playwright.expect(page.locator('.alt-report')).to_be_hidden()
            page.unroute('**/api/manager/agent-log-times?*')
            page.get_by_role('button',name='Refresh report').click()
            playwright.expect(page.locator('#altTable')).to_contain_text('Ama Agent')
            page.goto(base + '/_signin/agent')
            page.add_init_script("Object.defineProperty(navigator,'geolocation',{value:{getCurrentPosition:(success,error)=>setTimeout(()=>error({code:1}),600)}})")
            page.goto(base + '/log-time')
            start = page.get_by_role('button',name='Clock In / Start Work')
            playwright.expect(start).to_be_enabled()
            start.click()
            playwright.expect(page.get_by_role('button',name='Lunch Start')).to_be_disabled()
            playwright.expect(page.locator('#attStatusPill')).to_have_text('At Work')
            for name in ('Lunch Start','Lunch Return','Clock Out / End Work'):
                button = page.get_by_role('button',name=name)
                playwright.expect(button).to_be_enabled()
                button.click()
                if name == 'Lunch Start':
                    playwright.expect(page.locator('#attStatusPill')).to_have_text('At Lunch')
                elif name == 'Lunch Return':
                    playwright.expect(page.locator('#attStatusPill')).to_have_text('At Work')
                else:
                    playwright.expect(page.locator('#attStatusPill')).to_have_text('Closed for Day')
            playwright.expect(page.locator('#time-report_to_work')).to_have_text('08:06 am')
            for button in page.locator('[data-action]').all():
                playwright.expect(button).to_be_disabled()
            saved = db.attendance_workdays.find_one({'user_id':str(people['agent']),'attendance_date':'2026-10-07'})
            assert len(saved['events']) == 4
            assert all(event['location']['status'] == 'denied' for event in saved['events'])
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
