#!/usr/bin/env python3
"""Web application checks. Run against a fresh disposable build, before or after test_database.py.

The application runs inside this process through Flask's test client, against the real database. Each
request goes through sign-in, the entitlement check, form validation and the public procedures, just as
a browser request does. Only metadata rows are changed directly, with the build account, the way a
maintainer changes them.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import getpass
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import time

import mysql.connector

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # the repository root, for the app package
from app import create_app  # noqa: E402
from app.config import Settings  # noqa: E402

ADMIN, STAFF, STAFF2, CUSTOMER, CUSTOMER2 = 1, 2, 3, 4, 5


class Browser:
    """One person's browser: a cookie jar plus the CSRF token of the last page it loaded."""

    def __init__(self, app):
        self.client = app.test_client()
        self.csrf = None
        self.landed = None

    def page(self, path):
        response = self.client.get(path, follow_redirects=True)
        found = re.search(r'name="csrf-token" content="([^"]+)"', response.get_data(as_text=True))
        if found:
            self.csrf = found.group(1)
        self.landed = response.request.path
        return response

    def sign_in(self, login, password):
        form = self.client.get('/login').get_data(as_text=True)
        token = re.search(r'name="csrf_token" value="([^"]+)"', form).group(1)
        response = self.client.post('/login', data={'login': login, 'password': password, 'csrf_token': token})
        if response.status_code == 302:
            self.page(response.headers['Location'])  # sign-in starts a fresh session, so take its new token
        return response

    def get(self, path, **params):
        response = self.client.get(path, query_string=params)
        return response.status_code, response.get_json(silent=True)

    def post(self, path, payload=None, csrf=True):
        headers = {'X-CSRFToken': self.csrf} if csrf else {}
        response = self.client.post(path, json=payload or {}, headers=headers)
        return response.status_code, response.get_json(silent=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--disposable-db', required=True)
    args = parser.parse_args()
    db = args.disposable_db
    env = os.environ
    admin_password = env['DB_ADMIN_PASSWORD'] if 'DB_ADMIN_PASSWORD' in env else getpass.getpass('MySQL build account password: ')
    app_password = env.get('DB_APP_PASSWORD') or getpass.getpass('MySQL application account password: ')
    site_password = env.get('APP_ADMIN_PASSWORD') or getpass.getpass('Dashboard administrator password: ')
    demo_password = env.get('DEMO_PASSWORD') or getpass.getpass('Fictional staff/customer password: ')
    work = tempfile.mkdtemp(prefix='app-test-')
    settings = Settings({key: value for key, value in {
        'DB_NAME': db, 'DB_HOST': env.get('DB_HOST', '127.0.0.1'), 'DB_PORT': env.get('DB_PORT', '3306'),
        'DB_APP_PASSWORD': app_password, 'DB_SSL_CA': env.get('DB_SSL_CA'), 'APP_SECRET_KEY': secrets.token_hex(32),
        'APP_LOG_FILE': os.path.join(work, 'app.log'), 'WAREHOUSE_DIR': os.path.join(work, 'warehouse'),
        'DB_ETL_PASSWORD': 'not-the-password'}.items() if value is not None})  # so the sweep from the button fails on purpose
    app = create_app(settings)
    owner = mysql.connector.connect(**settings.connection_settings(env.get('DB_ADMIN_USER', 'root'), admin_password))
    passed = 0

    def sql(statement, params=()):
        cursor = owner.cursor()
        cursor.execute(statement, params)
        rows = cursor.fetchall() if cursor.with_rows else []
        cursor.close()
        return rows

    def one(statement, params=()):
        return sql(statement, params)[0][0]

    def check(name, condition):
        nonlocal passed
        if not condition:
            raise AssertionError(name)
        passed += 1
        print('PASS ' + name)

    def rejection(reference):
        rows = sql('SELECT OperationName, AccountID, ErrorCode FROM RejectedOperation WHERE ContextReference=%s', (reference,))
        return rows[0] if rows else None

    sql("SET time_zone='+00:00'")
    sql("SET @audit_source='MANUAL', @audit_reason='application test'")
    anonymous, admin, staff, staff2, customer, customer2 = (Browser(app) for _ in range(6))
    try:
        # --- Signing in -------------------------------------------------------------------------------
        status, data = anonymous.get('/api/me')
        check('T-76 an API request without a session gets 401 and the catalog code', status == 401 and data['code'] == 'unauthenticated')
        response = anonymous.client.get('/orders')
        check('T-76 a page request without a session goes to sign-in',
              response.status_code == 302 and response.headers['Location'].startswith('/login') and 'next=' in response.headers['Location'])
        before = one("SELECT COUNT(*) FROM RejectedOperation WHERE OperationName='sign_in'")
        wrong = anonymous.sign_in('staff', 'not-the-password').status_code
        unknown = anonymous.sign_in('nobody-' + secrets.token_hex(4), 'not-the-password').status_code
        check('T-66 a wrong password and an unknown login get the same refusal',
              wrong == unknown == 401 and one("SELECT COUNT(*) FROM RejectedOperation WHERE OperationName='sign_in'") == before + 2)
        landings = []
        for browser, login, password in ((admin, 'admin', site_password), (staff, 'staff', demo_password), (staff2, 'staff2', demo_password),
                                         (customer, 'customer', demo_password), (customer2, 'customer2', demo_password)):
            browser.sign_in(login, password)
            landings.append(browser.landed)
        check('T-66 each role lands on its first entitled screen', landings == ['/dashboard', '/dashboard', '/dashboard', '/catalog', '/catalog'])
        status, me = staff.get('/api/me')
        check('T-53 the person comes from the database session, not from the browser',
              status == 200 and me['account_id'] == STAFF and me['role'] == 'STAFF')

        # --- Entitlements are rows ----------------------------------------------------------------------
        check('T-67 the signed-in role carries its entitlements from RoleEntitlement',
              'SCREEN:DASHBOARD' in me['entitlements'] and 'SCREEN:ACCOUNTS' not in me['entitlements'])
        menu = staff.page('/dashboard').get_data(as_text=True)
        check('T-67 the menu lists only entitled screens', 'href="/products"' in menu and 'href="/accounts"' not in menu)
        response = staff.client.get('/accounts')
        check('T-67 an unentitled page is refused and the refusal is recorded',
              response.status_code == 403 and one("SELECT OperationName FROM RejectedOperation WHERE AccountID=%s "
                                                  "ORDER BY RejectionID DESC LIMIT 1", (STAFF,)) == '/accounts')
        description = one("SELECT Description FROM RoleEntitlement WHERE RoleCode='STAFF' AND AssetType='SCREEN' AND AssetName='DASHBOARD'")
        sql("DELETE FROM RoleEntitlement WHERE RoleCode='STAFF' AND AssetType='SCREEN' AND AssetName='DASHBOARD'")
        without, _ = staff.get('/api/dashboard')
        sql("INSERT INTO RoleEntitlement (RoleCode, AssetType, AssetName, Description) VALUES ('STAFF','SCREEN','DASHBOARD',%s)", (description,))
        restored, _ = staff.get('/api/dashboard')
        check('T-67 deleting an entitlement row closes the screen on the next request; inserting it reopens it',
              without == 403 and restored == 200)

        # --- Staff: products and stock, through the endpoints the products page uses ----------------
        category = staff.get('/api/indicators/PRODUCT_CATEGORY')[1]['values'][0]['code']
        code = 'APP-' + secrets.token_hex(3).upper()
        product = {'product_code': code, 'product_name': 'Application Test Kettle', 'category': category,
                   'unit_price': '24.00', 'unit_cost': '13.50', 'low_stock_threshold': '2'}
        status, data = staff.post('/api/products', dict(product, unit_price='24.005', low_stock_threshold='two'))
        check('T-72 the product form is validated from FormField with a message per field',
              status == 400 and set(data['fields']) == {'unit_price', 'low_stock_threshold'})
        status, data = staff.post('/api/products', dict(product, discount='10'))
        check('T-72 a field the form does not define is refused', status == 400 and 'discount' in data['fields'])
        status, data = staff.post('/api/products', product)
        product_id = data['result']['ProductID'] if status == 201 else None
        check('T-51 staff create a product through the API', status == 201 and one('SELECT AvailableQuantity FROM Inventory WHERE ProductID=%s',
                                                                                    (product_id,)) == 0)
        reference = 'app-stock-' + secrets.token_hex(4)
        status, data = staff.post('/api/products/%d/stock-adjustments' % product_id,
                                  {'quantity_change': '12', 'reason': 'Opening stock', 'adjustment_reference': reference})
        replay_status, replay = staff.post('/api/products/%d/stock-adjustments' % product_id,
                                           {'quantity_change': '12', 'reason': 'Opening stock', 'adjustment_reference': reference})
        check('T-51 staff add stock, and a repeated submission returns the original result with a warning',
              status == 200 and data['result']['AfterQuantity'] == 12 and replay_status == 200 and replay['result']['Replayed'] == 1
              and replay['warning']['class'] == 'WARNING' and one('SELECT AvailableQuantity FROM Inventory WHERE ProductID=%s', (product_id,)) == 12)
        status, _ = customer.post('/api/products', dict(product, product_code=code + 'X'))
        check('T-51 a customer cannot reach a staff procedure through its endpoint', status == 403)

        # RQ-02 on the Low stock screen: threshold 3, stock 3, 2 and 4, and an inactive product with stock 2.
        # The codes sort the other way round from the quantities, so a list sorted by code would fail.
        prefix = 'T40-' + secrets.token_hex(2).upper()
        for suffix, units, active in (('A', 3, True), ('B', 2, True), ('C', 4, True), ('D', 2, False)):
            fields = dict(product, product_code=prefix + suffix, product_name='Low stock fixture ' + suffix, low_stock_threshold='3')
            new_id = staff.post('/api/products', fields)[1]['result']['ProductID']
            staff.post('/api/products/%d/stock-adjustments' % new_id,
                       {'quantity_change': str(units), 'reason': 'Low stock fixture', 'adjustment_reference': prefix + suffix})
            if not active:
                edit = {k: fields[k] for k in ('product_name', 'category', 'unit_price', 'unit_cost', 'low_stock_threshold')}
                staff.post('/api/products/%d' % new_id, dict(edit, is_active='0'))
        status, data = staff.get('/api/grids/products/rows', low_stock='1', limit='200')
        listed = [(r['available'], r['code']) for r in data['rows']] if status == 200 else []
        check('T-40 the low-stock list holds only active products at or below the threshold, fewest units first, then by code',
              [c for _, c in listed if c.startswith(prefix)] == [prefix + 'B', prefix + 'A'] and listed == sorted(listed))

        # --- Customer: an order, through the endpoint the shop page uses ------------------------------
        delivery = {'recipient_name': 'App Test', 'street_address': '1 Test Street', 'city': 'Newark', 'country': 'US',
                    'region': 'NJ', 'postal_code': '07102'}

        def place(browser, quantity=1, csrf=True, region='NJ'):
            return browser.post('/api/orders', {'submission_reference': 'app-' + secrets.token_hex(6), 'delivery': dict(delivery, region=region),
                                                'lines': [{'product_id': product_id, 'quantity': quantity}]}, csrf=csrf)

        orders_before = one('SELECT COUNT(*) FROM OrderHeader')
        status, data = place(customer, csrf=False)
        check('T-46 a write without the CSRF token is refused before it reaches the database',
              status == 400 and data['code'] == 'invalid:csrf' and one('SELECT COUNT(*) FROM OrderHeader') == orders_before)
        status, data = place(customer, region='ZZ')
        check('T-56 the state must come from REGION_{country}, checked in the application too', status == 400 and 'region' in data['fields'])
        sql("INSERT INTO IndicatorValue (IndicatorName, IndicatorValue, Description, DisplayOrder) VALUES ('COUNTRY', 'CA', 'Canada', 20)")
        status, data = customer.post('/api/orders', {'submission_reference': 'app-' + secrets.token_hex(6), 'delivery': dict(delivery, country='CA', region=''),
                                                     'lines': [{'product_id': product_id, 'quantity': 1}]})
        check('T-56 a country added with one INSERT, with no state list, takes orders without a state, as the database allows',
              status == 201 and one('SELECT Country FROM OrderHeader WHERE OrderID=%s', (data['result']['OrderID'],)) == 'CA')
        status, data = place(customer, quantity=50)
        check('T-74 a database rejection comes back with the catalog class, status and message',
              status == 409 and data['code'] == 'conflict:insufficient_stock' and data['class'] == 'REJECTED'
              and data['message'] == one("SELECT UserMessage FROM ErrorCatalog WHERE ErrorCode='conflict:insufficient_stock'"))
        check('T-74 the reference on the error matches the RejectedOperation row', rejection(data['reference']) ==
              ('sp_place_order', CUSTOMER, 'conflict:insufficient_stock'))
        status, data = place(customer, quantity=2)
        order_id = data['result']['OrderID'] if status == 201 else None
        check('T-51 a customer places an order through the API', status == 201 and data['result']['OrderValue'] == '48.00')
        other_status, other = place(customer2)
        other_order = other['result']['OrderID']

        # --- A lost response: the connection breaks while the order is still running -----------------
        # The order waits for a stock row the build account holds; the test then ends the application's
        # database connection, so nobody can tell whether the order was saved.
        lost_reference = 'app-lost-' + secrets.token_hex(4)
        lost_order = {'submission_reference': lost_reference, 'delivery': delivery, 'lines': [{'product_id': product_id, 'quantity': 1}]}
        locker = mysql.connector.connect(**settings.connection_settings(env.get('DB_ADMIN_USER', 'root'), admin_password))
        locker.start_transaction()
        held = locker.cursor()
        held.execute('SELECT AvailableQuantity FROM Inventory WHERE ProductID=%s FOR UPDATE', (product_id,))
        held.fetchall()
        waiting = None
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(customer.post, '/api/orders', lost_order)
                for _ in range(100):
                    found = sql("SELECT t.trx_mysql_thread_id FROM information_schema.INNODB_TRX t JOIN performance_schema.processlist p "
                                "ON p.ID=t.trx_mysql_thread_id WHERE t.trx_state='LOCK WAIT' AND p.USER=%s", (db + '_app',))
                    if found:
                        waiting = found[0][0]
                        sql('KILL CONNECTION %d' % waiting)
                        break
                    time.sleep(0.1)
                lost_status, lost = pending.result(timeout=60)
        finally:
            locker.rollback()
            locker.close()
        check('T-43 a connection lost during an order answers unconfirmed, with what to do next',
              waiting is not None and lost_status == 503 and (lost or {}).get('code') == 'unconfirmed' and (lost or {}).get('class') == 'RETRYABLE')
        retry_status, retried = customer.post('/api/orders', lost_order)
        check('T-43 the retry with the same reference creates exactly one order',
              retry_status == 201 and one('SELECT COUNT(*) FROM OrderHeader WHERE SubmissionReference=%s', (lost_reference,)) == 1)

        # --- What a customer may see ----------------------------------------------------------------
        status, data = customer.get('/api/orders/%d' % order_id)
        check('T-30 a customer sees own order without cost, profit, or the audit events',
              status == 200 and 'AcceptedUnitCost' not in data['lines'][0] and 'profit' not in data['totals'] and data['events'] == [])
        status, data = customer.get('/api/orders/%d' % other_order)
        check("T-30 another customer's order looks exactly like a missing one", status == 404 and data['code'] == 'not_found:order')
        status, data = customer.post('/api/orders/%d/actions/CANCEL' % other_order, {'inputs': {'reason': 'Not mine'}})
        check("T-30 a customer cannot act on another customer's order", status == 404)
        status, data = customer.get('/api/grids/orders/rows', limit=200)
        ids = [r['order_id'] for r in data['rows']]
        check('T-30 the order grid is scoped to the customer on the server',
              status == 200 and order_id in ids and other_order not in ids and 'customer' not in data['rows'][0]
              and one('SELECT COUNT(*) FROM OrderHeader WHERE CustomerID=%s', (CUSTOMER,)) >= len(ids))
        status, data = customer.get('/api/grids/orders/rows', carrier='UPS')
        check('T-30 a staff-only filter is refused for a customer', status == 400)

        # --- Control page: query plans and refused direct changes ------------------------------------
        page_status = staff.client.get('/control').status_code
        status, _ = staff.post('/api/control/direct-writes')
        check('T-91 only an administrator may open the Control page or run its checks',
              page_status == 403 and status == 403 and admin.client.get('/control').status_code == 200)
        status, data = admin.get('/api/control')
        plans = {p['key']: admin.post('/api/control/plan', {'plan': p['key']}) for p in data['plans']}
        check('T-91 every listed query returns its plan through the application account',
              len(plans) == 8 and all(s == 200 and p['tree'].startswith('->') for s, p in plans.values())
              and plans['order_audit'][1]['analyzed'] and not plans['audit_today_lag'][1]['analyzed']
              and 'Window aggregate' in plans['audit_today_lag'][1]['tree'])
        status, _ = admin.post('/api/control/plan', {'plan': 'SELECT 1'})
        check('T-91 a query that is not on the list is refused', status == 400)
        product = one('SELECT MIN(ProductID) FROM Product')
        price = one('SELECT CurrentUnitPrice FROM Product WHERE ProductID=%s', (product,))
        versions = one('SELECT COUNT(*) FROM ProductHistory WHERE ProductID=%s', (product,))
        status, data = admin.post('/api/control/direct-writes')
        check('T-92 MySQL refuses direct writes by the application account, and nothing changes',
              status == 200 and len(data['attempts']) == 2 and all(a['refused'] and a['errno'] == 1142 for a in data['attempts'])
              and one('SELECT CurrentUnitPrice FROM Product WHERE ProductID=%s', (product,)) == price
              and one('SELECT COUNT(*) FROM ProductHistory WHERE ProductID=%s', (product,)) == versions)
        status, data = admin.post('/api/control/unentitled-action', {'order_id': other_order})
        check('T-93 the workflow procedure refuses an action for a role that may not take it, and records the attempt',
              status == 200 and data['refused'] and data['code'] == 'forbidden' and data['status_before'] == data['status_after'] == 'PENDING'
              and one('SELECT StatusCode FROM OrderHeader WHERE OrderID=%s', (other_order,)) == 'PENDING'
              and rejection(data['reference']) == ('sp_order_action', ADMIN, 'forbidden'))

        # --- The workflow comes from WorkflowTransition -----------------------------------------------
        status, data = customer.get('/api/orders/%d' % order_id)
        customer_actions = [a['action'] for a in data['actions']]
        status, data = staff.get('/api/orders/%d' % order_id)
        staff_actions = [a['action'] for a in data['actions']]
        check('T-73 the actions offered are the active transition rows for the role and status',
              customer_actions == [] and set(staff_actions) == {'MARK_READY', 'CANCEL'})
        status, data = customer.post('/api/orders/%d/actions/MARK_READY' % order_id)
        check('T-73 a customer pressing a staff action is refused by the procedure', status == 403 and data['code'] == 'forbidden:transition')
        sql("UPDATE WorkflowTransition SET IsActive=1 WHERE WorkflowName='ORDER' AND RoleCode='CUSTOMER' AND ActionCode='CANCEL'")
        try:
            offered = [a['action'] for a in customer2.get('/api/orders/%d' % other_order)[1]['actions']]
            status, data = customer2.post('/api/orders/%d/actions/CANCEL' % other_order, {'inputs': {'reason': 'Ordered by mistake'}})
            check('T-73 activating one transition row lets customers cancel their own pending orders, with no code change',
                  offered == ['CANCEL'] and status == 200 and data['result']['StatusCode'] == 'CANCELLED')
        finally:
            sql("UPDATE WorkflowTransition SET IsActive=0 WHERE WorkflowName='ORDER' AND RoleCode='CUSTOMER' AND ActionCode='CANCEL'")

        # --- Staff move the order through the workflow ----------------------------------------------
        status, ready = staff.post('/api/orders/%d/actions/MARK_READY' % order_id)
        check('T-51 staff mark the order ready', status == 200 and ready['result']['StatusCode'] == 'READY_TO_SHIP')
        status, data = staff.post('/api/orders/%d/actions/DISPATCH' % order_id, {'inputs': {'carrier': 'UPS'}})
        check('T-59 the dispatch form needs a tracking number, reported on that field', status == 400 and set(data['fields']) == {'tracking_number'})
        new_carrier = 'TC' + secrets.token_hex(2).upper()
        sql("INSERT INTO IndicatorValue (IndicatorName, IndicatorValue, Description, DisplayOrder) VALUES ('CARRIER', %s, 'Test Courier', 90)",
            (new_carrier,))
        listed = [v['code'] for v in staff.get('/api/indicators/CARRIER')[1]['values']]
        check('T-71 a carrier inserted into IndicatorValue is offered at once, with no restart', new_carrier in listed)
        tracking = 'APP' + secrets.token_hex(5).upper()
        status, shipped = staff.post('/api/orders/%d/actions/DISPATCH' % order_id, {'inputs': {'carrier': new_carrier, 'tracking_number': tracking}})
        check('T-71 the new carrier is accepted by the form and by the procedure',
              status == 200 and shipped['result']['StatusCode'] == 'SHIPPED'
              and one('SELECT Carrier FROM Shipment WHERE OrderID=%s', (order_id,)) == new_carrier)
        sql("UPDATE IndicatorValue SET IsActive=0 WHERE IndicatorName='CARRIER' AND IndicatorValue=%s", (new_carrier,))
        status, data = staff.post('/api/orders/%d/actions/CORRECT_TRACKING' % order_id,
                                  {'inputs': {'carrier': new_carrier, 'tracking_number': tracking + '9', 'reason': 'Typo'}})
        check('T-71 once deactivated, the carrier is refused for new input', status == 400 and 'carrier' in data['fields'])
        status, data = staff2.post('/api/orders/%d/actions/MARK_READY' % order_id)
        check('T-74 a stale page (the order already moved on) gets conflict:status, recorded with its reference',
              status == 409 and data['code'] == 'conflict:status' and rejection(data['reference']) == ('sp_order_action', STAFF2, 'conflict:status'))
        status, data = admin.post('/api/orders/%d/actions/CANCEL' % order_id, {'inputs': {'reason': 'Admin'}})
        check('T-51 the administrator has no workflow actions and is refused at the endpoint', status == 403)

        # --- Audit trail ------------------------------------------------------------------------------
        status, data = admin.get('/api/audit/record', entity='Order', id=str(order_id))
        changes = [e for e in data['events'] if e['TableName'] == 'OrderHeader' and e['Attribute'] == 'StatusCode']
        check('T-77 the record timeline shows every status change with the person and source',
              status == 200 and [e['NewValue'] for e in changes] == ['PENDING', 'READY_TO_SHIP', 'SHIPPED']
              and [e['ChangedBy'] for e in changes] == ['customer', 'staff', 'staff'] and {e['ChangeSource'] for e in changes} == {'UI'})
        check('T-77 the reference returned by an action is the correlation ID on its history rows',
              changes[1]['CorrelationID'] == ready['reference'] and changes[2]['CorrelationID'] == shipped['reference'])
        status, data = admin.get('/api/audit/snapshot', entity='Order', id=str(order_id), as_of=changes[1]['EventTime'])
        check('T-77 the snapshot as of the ready time shows READY_TO_SHIP and no shipment yet',
              status == 200 and data['tables']['OrderHeader']['rows'][0]['StatusCode'] == 'READY_TO_SHIP'
              and data['tables']['Shipment']['rows'] == [] and data['tables']['OrderLine']['key'] == ['OrderID', 'LineNumber'])
        status, data = admin.get('/api/grids/audit/rows', entity='Order', record_id=str(order_id), table='OrderHeader')
        check('T-77 the audit grid filters one record through the typed root columns',
              status == 200 and data['rows'] and {r['root_id'] for r in data['rows']} == {str(order_id)})
        status, data = admin.get('/api/audit/record', entity='Indicator', id='CARRIER')
        check("T-77 metadata changes are audited too, under the maintainer's MySQL account",
              any(e['RecordKey'] == 'CARRIER:' + new_carrier and e['Attribute'] == 'IsActive' and e['NewValue'] == '0' and e['ChangeSource'] == 'MANUAL' and e['ActingSystem'].startswith(env.get('DB_ADMIN_USER', 'root'))
                  for e in data['events']))
        status, _ = staff.get('/api/audit/record', entity='Order', id=str(order_id))
        check('T-49 staff cannot open the audit trail', status == 403)

        # --- Grids: keyset pages, counts, and SQL-like input -------------------------------------------
        expected = [r[0] for r in sql('SELECT OrderID FROM OrderHeader ORDER BY SubmittedAt DESC, OrderID DESC LIMIT 60')]
        seen, cursor = [], None
        for _ in range(20):
            params = {'limit': 3} | ({'after': cursor} if cursor else {})
            status, data = staff.get('/api/grids/orders/rows', **params)
            seen += [r['order_id'] for r in data['rows']]
            cursor = data['next']
            if not cursor:
                break
        check('T-68 keyset pages join up with no gap or duplicate', seen == expected[:len(seen)] and len(seen) == min(len(expected), 60)
              and len(set(seen)) == len(seen))
        status, data = staff.get('/api/grids/orders/rows', after='not a cursor')
        check('T-68 a malformed page cursor is refused', status == 400)
        status, counted = staff.get('/api/grids/orders/count', status='SHIPPED')
        status2, again = staff.get('/api/grids/orders/count', status='SHIPPED')
        check('T-69 the row count matches SQL and is then served from the short cache',
              counted['count'] == one("SELECT COUNT(*) FROM OrderHeader WHERE StatusCode='SHIPPED'") and not counted['cached'] and again['cached'])
        status, data = staff.get('/api/grids/orders/rows', customer="' OR '1'='1")
        status2, data2 = staff.get('/api/grids/orders/rows', customer='%')
        check('T-46 SQL-like and wildcard filter text is matched literally', status == status2 == 200 and data['rows'] == [] and data2['rows'] == [])
        status, _ = staff.get('/api/grids/orders/rows', order_id='1 OR 1=1')
        status2, _ = staff.get('/api/grids/orders/rows', StatusCode='SHIPPED')
        check('T-46 a non-numeric number filter and a filter outside the whitelist are refused', status == status2 == 400)
        answers = [staff.get('/api/grids/orders/rows', limit='abc')[0], admin.get('/api/grids/audit/rows', page='x')[0],
                   staff.get('/api/grids/orders/rows', order_id='²')[0]]
        check('T-46 a page size, page number or number filter that is not plain digits is refused, not a server error', answers == [400, 400, 400])
        status, data = admin.get('/api/grids/audit/rows', page=100000)
        check('T-70 the numbered audit pages stop at the depth cap', status == 200 and data['page'] == 200)

        # --- Dashboard and reports ---------------------------------------------------------------------
        status, data = staff.get('/api/dashboard')
        today = one('SELECT COUNT(*) FROM OrderHeader WHERE SubmittedAt >= UTC_DATE()')
        check('T-78 the dashboard counts match SQL for the day', status == 200 and data['placed']['orders'] == today
              and [s['status'] for s in data['open_orders']] == ['PENDING', 'READY_TO_SHIP'] and len(data['trend']) == 30)
        status, _ = staff.get('/api/dashboard', date='26/11/2026')
        check('T-78 a malformed dashboard date is refused', status == 400)
        start, end = '2000-01-01', datetime.now(timezone.utc).strftime('%Y-%m-%d')
        status, data = admin.get('/api/reports/monthly-sales', start=start, end=end)
        check('T-41 RQ-03 through the API matches v_shipped_order_value', status == 200 and data['total']['sales'] ==
              str(one('SELECT COALESCE(SUM(OrderValue), 0) FROM v_shipped_order_value')))
        status, _ = admin.get('/api/reports/monthly-sales', start=end, end=start)
        check('T-42 a reversed date range is refused', status == 400)
        status, _ = staff.get('/api/reports/monthly-sales', start=start, end=end)
        check('T-51 staff cannot run the administrator reports', status == 403)
        status, data = admin.get('/api/warehouse/status')
        check('T-80 the warehouse status says when no sweep has run yet', status == 200 and data['ready'] is False)
        status, data = admin.post('/api/warehouse/sweep')
        status2, data2 = admin.get('/api/warehouse/status')
        check('T-80 a failed sweep returns the retryable catalog error, and the status lists it with its reason',
              status == 503 and data['code'] == 'failed:sweep' and data['class'] == 'RETRYABLE' and status2 == 200
              and data2['ready'] is False and data2['sweeps'][0][2] == 'FAILED' and 'denied' in data2['sweeps'][0][7])

        # --- Accounts ----------------------------------------------------------------------------------
        status, data = admin.post('/api/accounts/%d' % CUSTOMER2, {'role': 'STAFF', 'display_name': 'Second Customer',
                                                                    'contact_email': 'customer2@example.invalid', 'customer_name': 'Second Customer',
                                                                    'is_active': '1'})
        check('T-09 the read-only role cannot be changed through the edit form', status == 400 and 'role' in data['fields'])
        account = admin.get('/api/accounts/%d' % CUSTOMER2)[1]['account']
        edit = {'display_name': account['DisplayName'], 'contact_email': account['ContactEmail'], 'customer_name': account['CustomerName'] + ' Ltd',
                'is_active': '1'}
        status, data = admin.post('/api/accounts/%d' % CUSTOMER2, edit)
        check('T-79 a customer account can be edited, with the profile name the form shows for customers',
              status == 200 and one('SELECT CustomerName FROM Customer WHERE CustomerID=%s', (CUSTOMER2,)) == account['CustomerName'] + ' Ltd')
        status, data = admin.post('/api/accounts/%d' % CUSTOMER2, dict(edit, is_active='0'))
        status2, data2 = customer2.get('/api/me')
        check('T-08 deactivation ends a page that is already open', status == 200 and status2 == 401)
        admin.post('/api/accounts/%d' % CUSTOMER2, dict(edit, customer_name=account['CustomerName']))
        cookie = staff.client.get_cookie('session').value
        staff.client.post('/logout', data={'csrf_token': staff.csrf})
        staff.client.set_cookie('session', cookie)
        status, _ = staff.get('/api/me')
        check('T-08 a signed-out cookie cannot be replayed', status == 401)

        # --- Security headers --------------------------------------------------------------------------
        response = admin.client.get('/api/me')
        page = admin.client.get('/dashboard')
        policy = page.headers.get('Content-Security-Policy', '')
        check('T-75 pages send a strict content security policy and framing protection',
              "script-src 'self'" in policy and "frame-ancestors 'none'" in policy and page.headers.get('X-Frame-Options') == 'DENY'
              and page.headers.get('X-Content-Type-Options') == 'nosniff')
        check('T-75 API responses are never cached', response.headers.get('Cache-Control') == 'no-store')
        login_cookie = Browser(app)
        form = login_cookie.client.get('/login').get_data(as_text=True)
        token = re.search(r'name="csrf_token" value="([^"]+)"', form).group(1)
        response = login_cookie.client.post('/login', data={'login': 'admin', 'password': site_password, 'csrf_token': token})
        cookie_header = response.headers.get('Set-Cookie', '')
        check('T-75 the session cookie is HttpOnly and SameSite', 'HttpOnly' in cookie_header and 'SameSite=Lax' in cookie_header)
        print(f'{passed} application checks passed against {db} at ' + datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'))
    finally:
        owner.close()


if __name__ == '__main__':
    main()
