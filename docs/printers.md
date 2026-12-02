# Printers

The executive and admin menus link to `/printers`. The original `/printer-devices` address remains available, using the same registry and APIs.

Choose **Add Printer** to open the browser's Bluetooth device chooser. The selected BLE device's advertised name fills both printer and Bluetooth name fields automatically. Choose an active approved agent, or leave it unassigned, then save. The form contains only printer name, Bluetooth name, **Printer status** (Working/Faulty) and the optional agent selector. Selecting an already registered name opens its existing assignment instead of creating another record. **Add manually** supports devices that cannot appear in the browser chooser. Existing legacy identifiers and notes remain stored when editing; those fields are no longer shown in the form.

Use Chrome on Android with HTTPS and an advertising BLE printer. Classic-only Bluetooth printers may not appear. The browser chooses a device and exposes its name; registration does not send printer commands or establish a persistent print connection. Hardware MAC addresses are not exposed by Web Bluetooth. Opaque browser device IDs are not stored as hardware identities.

**Add Printer** remains clickable if Bluetooth discovery is unavailable: it opens the registration form and explains whether HTTPS or a compatible browser is needed. A failed Select2/jQuery load does not prevent the form from opening; users see a search-loading message and can save the printer unassigned. The page versions its main script and stylesheet to avoid mixing old assets with a changed form.

Fleet cards show total registered, assigned, available working, faulty and recently deleted printers. Active totals exclude deleted records and cover the whole fleet even when search or filters are applied. Faulty printers can retain their agent assignment so custody is still visible; they are excluded from available working printers. Legacy records without `printer_status` derive Working from active condition and Faulty from maintenance/retired condition. The registry includes assignment controls and handover history, with a card layout on phones. Agents can be searched by name, phone, username, branch or ID.

**Delete** moves a printer into the **Recently deleted** tab using an atomic soft deletion. The document retains its identifiers, notes and history. `deleted_by` stores the authenticated actor's ID, name and role; `deleted_at` stores deletion time. The previous agent is retained in `deleted_assignment`, while current custody is released so the agent can receive another printer. Deleted identifiers remain reserved: restore the existing record rather than registering it again. **Restore** returns the same printer unassigned, retains its history and records the restoring actor. Restoring cannot take a current assignment from another printer. There is no permanent-delete or automatic expiry action.

`DELETE /api/printer-devices/<id>` and `POST /api/printer-devices/<id>/restore` both require admin/executive authorization, the existing CSRF header and a JSON body containing only the current integer `revision`. Client-supplied deleting identities are rejected. Deleted printers are excluded from ordinary listing and editing; `view=deleted` lists them. Status filtering uses `printer_status=working|faulty`. No migration or additional index is needed.

Agent assignment uses Select2 with server-side search after one typed character, a 250 ms debounce, cursor pagination, and a clear control for leaving the printer unassigned. Dropdowns stay inside the printer dialog. Occupied agents are disabled; assignment uniqueness is also enforced by the server. Pinned jQuery 3.7.1 and Select2 4.0.13 assets and their licenses are served locally under `static/vendor`.

Each printer uses the user-supplied Cloudflare image at `https://imagedelivery.net/h9fmMoa1o2c2P55TcWJGOg/05317ab3-3c9b-45dc-b926-784edf0b8800/public`. The surrounding glow hue is derived from the printer ID and remains stable on refresh and across devices; no printer records are updated for this visual effect.

Existing registry safeguards remain in place: CSRF and admin/executive authorization, unique normalized identifiers, one assigned printer per agent, revision checks for concurrent edits, and atomic assignment/history updates. Live unique indexes were verified during implementation; no live printer records were added or changed. For a new database, apply the reviewed plan at `docs/printer-registry-indexes.json` through the existing index management workflow. Receipt-printing permissions remain managed in Printer Access.

Validation: `python -m pytest tests/test_printer_devices.py tests/test_printer_devices_browser.py -q`. Browser tests simulate the Bluetooth chooser and test successful registration/assignment, duplicate selection, nameless devices, cancellation and unsupported browsers; physical printer discovery requires the user's device and browser permission.

## Running in SMLEMP-New (v2)

This copy includes the same printer routes, service, template, assets and tests as the main app. Start/restart the Flask server from the `SMLEMP-New` directory, then open `/printers` through its executive or admin menu.

V2's existing database configuration requires `MONGODB_URI` (or `MONGO_URI`) and `MONGODB_DB` (or `MONGO_DB_NAME`) in its environment or `.env` file. The local ignored environment file now uses the main app's existing connection. Live connectivity and required printer uniqueness indexes were verified successfully. Both local apps share the existing printer registry with this connection. The 48 isolated tests also passed. For a separate database, apply the reviewed printer index plan using v2's existing deployment workflow before registration:

```powershell
python -m scripts.manage_indexes --apply docs/printer-registry-indexes.json
```

The page uses the supplied image URL directly; no downloaded image asset is required.

Local v2 verification completed on 25 November 2026: full Flask startup succeeded, the printer page redirects unauthenticated visitors to login, the API returns 401 without a session, and the main printer/Select2 scripts load successfully. V2 runs separately on port 5001, leaving the main app on port 5000 available. Start it from the v2 directory with:

```powershell
python -m flask --app app run --host 127.0.0.1 --port 5001 --no-reload
```

Open `http://127.0.0.1:5001/printers` and sign in with an executive or admin account. Keep the local environment file out of version control.


Bluetooth discovery excludes names already registered, including deleted records whose names remain reserved. The complete exclusion list is loaded into the page independently of pagination and filters, and refreshed after saves, delete/restore actions and manual refresh. A selected name is checked again against current server data before a registration form opens. Supporting Chromium browsers use Web Bluetooth exclusion filters; older browsers may still display registered devices but cannot open a duplicate registration form for them. Positive discovery filters cover printable ASCII name prefixes plus non-ASCII first characters already present in the fleet. A new printer name beginning with another non-ASCII character can be added manually. Identifier uniqueness remains enforced by the database.
