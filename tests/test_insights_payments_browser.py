from pathlib import Path
from threading import Thread

from flask import session
import pytest
import requests
from werkzeug.serving import make_server

from test_insights_payments import insights_flow
from test_work_time import work_flow
from test_insights_stock import stock_flow

playwright = pytest.importorskip('playwright.sync_api')


def test_insights_customer_money_held_filters_charts_and_mobile(stock_flow):
    client,db,_,people,pid,first,_,_,entry = stock_flow
    cid = db.customers.find_one({'name':'Ongoing Customer'})['_id']
    app = client.application
    @app.get('/_signin/<role>')
    def signin(role):
        session.clear();session.update(role=role,user_id=str(people[role]));session[role+'_id']=str(people[role])
        return 'ok'
    artifacts = Path(__file__).resolve().parents[1] / '.test-tools'
    artifacts.mkdir(exist_ok=True)
    # Use real chart and layout libraries, cached to avoid repeated CDN fetches.
    dependencies = {}
    for name,url in [('insights-tailwind.js','https://cdn.tailwindcss.com?plugins=forms,container-queries'),
                     ('insights-chart.js','https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js')]:
        target = artifacts/name
        if not target.exists():
            response=requests.get(url,timeout=20);response.raise_for_status();target.write_text(response.text,encoding='utf-8')
        dependencies[name]=target.read_text(encoding='utf-8')
    server=make_server('127.0.0.1',0,app,threaded=True)
    Thread(target=server.serve_forever,daemon=True).start()
    base=f'http://127.0.0.1:{server.server_port}'
    errors=[]
    try:
        with playwright.sync_playwright() as p:
            browser=p.chromium.launch(headless=True,channel='msedge')
            context=browser.new_context(viewport={'width':1440,'height':1100})
            def dependency(route):
                if 'cdn.tailwindcss.com' in route.request.url:
                    route.fulfill(content_type='application/javascript',body=dependencies['insights-tailwind.js'])
                elif 'chart.umd.min.js' in route.request.url:
                    route.fulfill(content_type='application/javascript',body=dependencies['insights-chart.js'])
                else:route.abort()
            context.route('https://**',dependency)
            page=context.new_page();page.set_default_timeout(15000)
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(base+'/_signin/executive')
            page.goto(base+'/reports/insights')
            playwright.expect(page.locator('#liabilityTotal')).to_have_text('1,858.00')
            playwright.expect(page.locator('#stockCostTotal')).to_have_text('3,200.00')
            playwright.expect(page.locator('#stockCostCaption')).to_have_text('15 units · 1 products on hand')
            page.locator('#managerFilter').select_option(str(people['manager']))
            playwright.expect(page.locator('#liabilityTotal')).to_have_text('870.00')
            playwright.expect(page.locator('#stockCostTotal')).to_have_text('1,700.00')
            playwright.expect(page.locator('#stockCostTotalInline')).to_have_text('1,700.00')
            playwright.expect(page.locator('#stockCostTotalDetail')).to_have_text('1,700.00')
            playwright.expect(page.locator('#stockCostRows')).to_contain_text('Accra Main')
            playwright.expect(page.locator('#stockCostRows')).not_to_contain_text('Kumasi Main')
            playwright.expect(page.locator('#liabilityBreakdown')).to_contain_text('SUSU balance GHS 370.00')
            playwright.expect(page.locator('#customerMoneyHeld')).to_contain_text('770.00')
            playwright.expect(page.locator('#customerMoneyHeld')).not_to_contain_text('Completed Customer')
            playwright.expect(page.locator('#liabilityCount')).to_have_text('2')
            assert page.evaluate("Chart.getChart('liabilityShareChart').data.datasets[0].data.reduce((a,b)=>a+b,0)") == 870
            page.locator('#rangeFilter').select_option('custom')
            page.locator('#startDate').fill('2026-10-01');page.locator('#endDate').fill('2026-10-07')
            page.locator('#applyFilters').click()
            playwright.expect(page.locator('#rangeLabel')).to_have_text('Custom range')
            playwright.expect(page.locator('#liabilityTotal')).to_have_text('870.00')
            assert page.evaluate("Chart.getChart('trendChart').data.datasets[1].data.reduce((a,b)=>a+b,0)") == -180
            page.wait_for_function("getComputedStyle(document.getElementById('pageLoader')).opacity === '0'")
            for chart in page.locator('.insights-chart-plot').all():
                if chart.is_visible():
                    assert chart.bounding_box()['height'] >= 260
            page.screenshot(path=str(artifacts/'insights-liability-desktop.png'),full_page=True)
            page.set_viewport_size({'width':390,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
            page.screenshot(path=str(artifacts/'insights-liability-mobile.png'),full_page=True)
            page.route('**/reports/insights/data?*',lambda route:route.fulfill(status=503,json={'ok':False,'message':'Unable to refresh the financial report.'}))
            page.locator('#refreshFilters').click()
            playwright.expect(page.locator('#insightsError')).to_be_visible()
            page.unroute('**/reports/insights/data?*')
            db.customers.update_one({'_id':cid},{'$set':{'name':'<img src=x onerror="window.reportXss=true">'}})
            page.locator('#refreshFilters').click()
            playwright.expect(page.locator('#customerMoneyHeld')).to_contain_text('<img src=x')
            assert page.locator('#customerMoneyHeld img').count() == 0
            assert page.evaluate('window.reportXss') is None
            page.goto(base+'/_signin/manager');page.goto(base+'/reports/insights')
            playwright.expect(page.locator('#liabilityTotal')).to_have_text('870.00')
            page.locator('#resetFilters').click()
            playwright.expect(page.locator('#managerFilter')).to_have_value(str(people['manager']))
            playwright.expect(page.locator('#liabilityTotal')).to_have_text('870.00')
            db.inventory_products.update_one({'_id':pid},{'$push':{'entries':entry(first,-2,100,3)}})
            db.inventory_products.insert_one({'name':'Unpriced stock','entries':[entry(first,2,0,3)]})
            page.locator('#refreshFilters').click()
            playwright.expect(page.locator('#stockCostTotal')).to_have_text('1,500.00')
            playwright.expect(page.locator('#stockCostWarning')).to_contain_text('2 units have no valid cost')
            playwright.expect(page.locator('#stockCostRows')).to_contain_text('Not valued')
            assert not errors,errors
            browser.close()
    finally:server.shutdown()
