"""Real form/list workflow against isolated Mongo fixtures; no hardware needed."""
import os
from pathlib import Path
from threading import Thread

import pytest
from werkzeug.serving import make_server
from test_printer_devices import registry_app

playwright=pytest.importorskip('playwright.sync_api')


def search_agent(page, term):
    page.locator('#deviceDialog .select2-selection').click()
    field=page.locator('#deviceDialog .select2-search__field')
    field.fill('');field.press_sequentially(term)


def choose_agent(page, term, label):
    search_agent(page,term)
    page.locator('.select2-results__option').filter(has_text=label).first.click()


def test_registry_register_assign_search_return_and_history(registry_app,tmp_path):
    app,_,database,ids=registry_app
    app.jinja_loader=app.jinja_loader.loaders[-1]
    app.url_build_error_handlers.append(lambda error,endpoint,values:'/_unused/'+endpoint)
    server=make_server('127.0.0.1',0,app,threaded=True)
    Thread(target=server.serve_forever,daemon=True).start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with playwright.sync_playwright() as api:
            channel=os.environ.get('PLAYWRIGHT_CHANNEL') or ('msedge' if Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe').exists() else None)
            browser=api.chromium.launch(headless=True,channel=channel)
            page=browser.new_page(viewport={'width':1440,'height':1000})
            errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(base+'/_signin/executive');page.goto(base+'/printers')
            playwright.expect(page.locator('#deviceRows')).to_contain_text('No printers found')
            page.locator('#registerPrinter').click()
            page.locator('#displayName').fill('Accra printer 01')
            page.locator('#bluetoothName').fill('PT280A_TEST')
            choose_agent(page,'Agent','Agent | Accra')
            # Searching again must preserve a chosen custodian.
            search_agent(page,'Second')
            playwright.expect(page.locator('.select2-results__option').filter(has_text='Second | Accra')).to_be_visible()
            page.locator('.select2-search__field').press('Escape')
            assert page.locator('#assignedAgent').input_value()==str(ids['agent'])
            page.locator('#savePrinter').click()
            playwright.expect(page.locator('#deviceDialog')).not_to_be_visible()
            playwright.expect(page.locator('#deviceRows')).to_contain_text('PT280A_TEST')
            playwright.expect(page.locator('#metric-assigned')).to_have_text('1')
            # A second device cannot use the same identifier or custodian.
            page.locator('#registerPrinter').click()
            page.locator('#displayName').fill('Kumasi printer 02')
            page.locator('#bluetoothName').fill('PT280A_TEST')
            search_agent(page,'Agent')
            playwright.expect(page.locator('.select2-results__option').filter(has_text='already has Accra printer 01')).to_have_attribute('aria-disabled','true')
            page.locator('.select2-search__field').press('Escape')
            page.locator('#savePrinter').click()
            playwright.expect(page.locator('#deviceFormMessage')).to_contain_text('already registered')
            page.locator('#bluetoothName').fill('PT280A_TEST_02')
            page.locator('#savePrinter').click()
            playwright.expect(page.locator('#deviceDialog')).not_to_be_visible()
            playwright.expect(page.locator('#deviceRows tr')).to_have_count(2)
            first=page.locator('#deviceRows tr').filter(has_text='Accra printer 01')
            first.get_by_role('button',name='Manage assignment: Accra printer 01').click()
            choose_agent(page,'Second','Second | Accra')
            page.locator('#savePrinter').click()
            playwright.expect(first).to_contain_text('Second')
            first.get_by_role('button',name='History').click()
            playwright.expect(page.locator('#printerHistory')).to_contain_text('Reassigned')
            playwright.expect(page.locator('#printerHistory')).to_contain_text('Agent → Second')
            page.get_by_role('button',name='Close history').click()
            page.once('dialog',lambda dialog:dialog.accept())
            first.get_by_role('button',name='Return',exact=True).click()
            playwright.expect(page.locator('#metric-available')).to_have_text('2')
            page.locator('#deviceSearch').fill('Accra printer 01')
            playwright.expect(page.locator('#deviceRows tr')).to_have_count(1)
            page.locator('#deviceSearch').fill('')
            playwright.expect(page.locator('#deviceRows tr')).to_have_count(2)
            portraits=page.locator('.printer-avatar img')
            playwright.expect(portraits).to_have_count(2)
            assert portraits.evaluate_all('(images)=>images.every(img=>img.complete && img.naturalWidth>0)')
            colors=page.locator('.printer-avatar').evaluate_all('(items)=>items.map(item=>item.style.getPropertyValue("--printer-hue"))')
            assert len(set(colors))==2
            page.locator('#refreshDevices').click()
            playwright.expect(page.locator('#registryLoading')).to_contain_text('2 printers shown')
            assert colors==page.locator('.printer-avatar').evaluate_all('(items)=>items.map(item=>item.style.getPropertyValue("--printer-hue"))')
            # Screenshot uses only test fixtures, not live customer or agent data.
            page.screenshot(path=str(tmp_path/'printer-register-desktop.png'),full_page=True)
            page.set_viewport_size({'width':390,'height':844})
            playwright.expect(page.locator('.sidebar')).to_have_class('sidebar collapsed')
            playwright.expect(page.locator('.sidebar')).to_have_css('left','-260px')
            playwright.expect(page.get_by_role('button',name='Assign agent: Accra printer 01')).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.screenshot(path=str(tmp_path/'printer-register-mobile.png'),full_page=True)
            page.locator('#registerPrinter').click()
            assert page.evaluate('document.querySelector("#deviceDialog").scrollWidth <= document.querySelector("#deviceDialog").clientWidth')
            page.screenshot(path=str(tmp_path/'printer-register-mobile-form.png'),full_page=True)
            assert not errors,errors
            assert database.printer_access.count_documents({})==0
            assert database.payments.count_documents({})==0
            browser.close()
    finally:
        server.shutdown()


def test_browser_only_name_detection_and_failures(registry_app,tmp_path):
    app,_,database,ids=registry_app
    server=make_server('127.0.0.1',0,app,threaded=True)
    Thread(target=server.serve_forever,daemon=True).start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with playwright.sync_playwright() as api:
            channel=os.environ.get('PLAYWRIGHT_CHANNEL') or ('msedge' if Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe').exists() else None)
            browser=api.chromium.launch(headless=True,channel=channel)
            page=browser.new_page(viewport={'width':390,'height':844})
            page.add_init_script("""
              window.bluetoothCalls=0;window.bluetoothMode='named';
              Object.defineProperty(navigator,'bluetooth',{configurable:true,value:{requestDevice:async options=>{
                window.bluetoothCalls++;window.bluetoothOptions=options;
                if(window.bluetoothMode==='cancel')throw new DOMException('Cancelled','NotFoundError');
                return {name:window.bluetoothMode==='nameless'?undefined:'AUTO_PRINTER_TEST',id:'opaque-browser-id-not-a-mac',gatt:{connect(){throw new Error('GATT must not be used to read the chooser name');}}};
              }}});
            """)
            page.goto(base+'/_signin/executive');page.goto(base+'/printers')
            playwright.expect(page.get_by_role('heading',name='Printers',exact=True)).to_be_visible()
            assert page.evaluate('window.bluetoothCalls')==0
            page.get_by_role('button',name='Add Printer',exact=True).click()
            playwright.expect(page.locator('#deviceDialog')).to_be_visible()
            playwright.expect(page.locator('#displayName')).to_have_value('AUTO_PRINTER_TEST')
            playwright.expect(page.locator('#bluetoothName')).to_have_value('AUTO_PRINTER_TEST')
            playwright.expect(page.locator('#printerExtraDetails')).to_have_count(0)
            playwright.expect(page.locator('#printerNotes')).to_have_count(0)
            playwright.expect(page.locator('#handoverNote')).to_have_count(0)
            assert database.printer_devices.count_documents({})==0
            assert page.evaluate('window.bluetoothOptions')=={'acceptAllDevices':True}
            page.screenshot(path=str(tmp_path/'browser-name-detected.png'),full_page=True)
            choose_agent(page,'Agent','Agent | Accra')
            page.locator('#savePrinter').click()
            playwright.expect(page.locator('#deviceDialog')).not_to_be_visible()
            playwright.expect(page.locator('#deviceRows')).to_contain_text('Browser Bluetooth selection (client-reported)')
            assert database.printer_devices.find_one()['bluetooth_name']=='AUTO_PRINTER_TEST'
            assert database.printer_devices.find_one()['agent_id']==str(ids['agent'])
            playwright.expect(page.locator('#metric-total')).to_have_text('1')
            playwright.expect(page.locator('#metric-assigned')).to_have_text('1')
            # No app, hardware MAC or opaque browser identifier is required/stored.
            assert database.printer_devices.find_one()['mac_address']==''
            assert 'opaque-browser-id' not in str(database.printer_devices.find_one())
            page.evaluate("window.bluetoothMode='nameless'")
            page.locator('#detectPrinterName').click()
            playwright.expect(page.locator('#registryMessage')).to_contain_text('did not expose a Bluetooth name')
            playwright.expect(page.locator('#deviceDialog')).not_to_be_visible()
            page.evaluate("window.bluetoothMode='cancel'")
            page.locator('#detectPrinterName').click()
            playwright.expect(page.locator('#registryMessage')).to_contain_text('Classic-only')
            assert database.printer_devices.count_documents({})==1
            # A browser returning an excluded name cannot open a duplicate form.
            page.evaluate("window.bluetoothMode='named'")
            page.locator('#detectPrinterName').click()
            playwright.expect(page.locator('#registryMessage')).to_contain_text('already added to SmartLiving')
            playwright.expect(page.locator('#deviceDialog')).not_to_be_visible()
            options=page.evaluate('window.bluetoothOptions')
            assert options['exclusionFilters']==[{'name':'AUTO_PRINTER_TEST'}]
            assert 'acceptAllDevices' not in options
            assert {'namePrefix':'P'} in options['filters'] and {'namePrefix':'A'} in options['filters']
            # Editing the registered record still permits a manual name change.
            page.get_by_role('button',name='Manage assignment: AUTO_PRINTER_TEST',exact=True).click()
            page.locator('#bluetoothName').fill('MANUAL_PRINTER_TEST')
            page.locator('#savePrinter').click()
            playwright.expect(page.locator('#deviceDialog')).not_to_be_visible()
            assert database.printer_devices.find_one({'bluetooth_name':'MANUAL_PRINTER_TEST'})['bluetooth_name_source']=='Manually provided'
            unsupported=browser.new_page()
            unsupported.add_init_script("Object.defineProperty(navigator,'bluetooth',{value:undefined,configurable:true})")
            unsupported.goto(base+'/_signin/executive');unsupported.goto(base+'/printer-devices')
            playwright.expect(unsupported.locator('#detectPrinterName')).to_be_enabled()
            playwright.expect(unsupported.locator('#bluetoothDetectionSupport')).to_contain_text('does not provide Web Bluetooth')
            unsupported.locator('#detectPrinterName').click()
            playwright.expect(unsupported.locator('#deviceDialog')).to_be_visible()
            playwright.expect(unsupported.locator('#detectedPrinterInfo')).to_contain_text('register it manually')
            browser.close()
    finally:
        server.shutdown()


@pytest.mark.parametrize('failure',['insecure','missing_jquery','missing_select2'])
def test_add_printer_opens_when_bluetooth_or_search_assets_are_unavailable(registry_app,failure):
    app,_,database,_=registry_app
    server=make_server('127.0.0.1',0,app,threaded=True)
    Thread(target=server.serve_forever,daemon=True).start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with playwright.sync_playwright() as api:
            channel=os.environ.get('PLAYWRIGHT_CHANNEL') or ('msedge' if Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe').exists() else None)
            browser=api.chromium.launch(headless=True,channel=channel)
            page=browser.new_page();errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            if failure=='insecure':
                page.add_init_script("Object.defineProperty(window,'isSecureContext',{value:false,configurable:true})")
            else:
                page.route('**/vendor/select2/select2.min.js',lambda route:route.fulfill(body='',content_type='text/javascript'))
                if failure=='missing_jquery':page.route('**/vendor/jquery/jquery-3.7.1.min.js',lambda route:route.fulfill(body='',content_type='text/javascript'))
                page.add_init_script("Object.defineProperty(navigator,'bluetooth',{configurable:true,value:{requestDevice:async()=>({name:'FALLBACK_TEST'})}})")
            page.goto(base+'/_signin/executive');page.goto(base+'/printers')
            page.get_by_role('button',name='Add Printer',exact=True).click()
            playwright.expect(page.locator('#deviceDialog')).to_be_visible()
            if failure=='insecure':playwright.expect(page.locator('#detectedPrinterInfo')).to_contain_text('requires HTTPS')
            else:
                playwright.expect(page.locator('#displayName')).to_have_value('FALLBACK_TEST')
                playwright.expect(page.locator('#agentSearchMessage')).to_contain_text('Agent search did not load')
                page.locator('#savePrinter').click()
                playwright.expect(page.locator('#deviceDialog')).not_to_be_visible()
                assert database.printer_devices.find_one()['display_name']=='FALLBACK_TEST'
            assert not errors,errors
            browser.close()
    finally:server.shutdown()


def test_faulty_status_delete_attribution_and_restore_in_browser(registry_app,tmp_path):
    app,_,database,ids=registry_app
    server=make_server('127.0.0.1',0,app,threaded=True)
    Thread(target=server.serve_forever,daemon=True).start();base=f'http://127.0.0.1:{server.server_port}'
    try:
        with playwright.sync_playwright() as api:
            channel=os.environ.get('PLAYWRIGHT_CHANNEL') or ('msedge' if Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe').exists() else None)
            browser=api.chromium.launch(headless=True,channel=channel);page=browser.new_page(viewport={'width':1280,'height':1000})
            errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(base+'/_signin/executive');page.goto(base+'/printers');page.locator('#registerPrinter').click()
            page.locator('#displayName').fill('Field Printer 01');page.locator('#bluetoothName').fill('FIELD_TEST_01')
            page.locator('#deviceDialog').get_by_label('Printer status',exact=True).select_option('faulty')
            choose_agent(page,'Agent','Agent | Accra');page.locator('#savePrinter').click()
            playwright.expect(page.locator('#metric-faulty')).to_have_text('1')
            playwright.expect(page.locator('#metric-assigned')).to_have_text('1')
            playwright.expect(page.locator('#deviceRows .condition')).to_have_text('Faulty')
            page.once('dialog',lambda dialog:dialog.accept())
            page.get_by_role('button',name='Delete: Field Printer 01',exact=True).click()
            playwright.expect(page.locator('#metric-total')).to_have_text('0');playwright.expect(page.locator('#metric-deleted')).to_have_text('1')
            page.get_by_role('button',name='Recently deleted',exact=True).click()
            playwright.expect(page.locator('#deviceRows')).to_contain_text('Executive')
            playwright.expect(page.locator('#deviceRows')).to_contain_text('Previously assigned to Agent')
            playwright.expect(page.locator('#agentColumnHeading')).to_have_text('Deleted by')
            page.screenshot(path=str(tmp_path/'printer-recently-deleted-desktop.png'),full_page=True)
            page.set_viewport_size({'width':390,'height':844});page.screenshot(path=str(tmp_path/'printer-recently-deleted-mobile.png'),full_page=True)
            page.get_by_role('button',name='Restore: Field Printer 01',exact=True).click()
            playwright.expect(page.locator('#metric-deleted')).to_have_text('0')
            page.get_by_role('button',name='Printers',exact=True).click()
            playwright.expect(page.locator('#deviceRows')).to_contain_text('Field Printer 01')
            playwright.expect(page.locator('#metric-assigned')).to_have_text('0')
            assert database.printer_devices.find_one()['printer_status']=='faulty'
            assert database.printer_devices.find_one()['history'][-2]['actor']['id']==str(ids['executive'])
            assert not errors,errors
            browser.close()
    finally:server.shutdown()
