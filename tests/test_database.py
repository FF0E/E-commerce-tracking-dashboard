#!/usr/bin/env python3
"""Database integration checks. Run once against a fresh disposable build; tests keep their rows.

Every public procedure is called the way the web application calls it: through the application's
MySQL account, with a session the database issued, never with an actor ID or a timestamp.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
import getpass
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from threading import Barrier
import time
import uuid

import mysql.connector

ADMIN, STAFF, STAFF2, CUSTOMER, CUSTOMER2 = 1, 2, 3, 4, 5


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--disposable-db', required=True)
    args = parser.parse_args()
    db = args.disposable_db
    host = os.environ.get('DB_HOST', '127.0.0.1')
    settings = dict(host=host, port=int(os.environ.get('DB_PORT', '3306')), database=db, autocommit=True)
    if host not in ('127.0.0.1', 'localhost', '::1'):
        settings.update(ssl_ca=os.environ['DB_SSL_CA'], ssl_verify_cert=True, ssl_verify_identity=True)
    admin_password = os.environ.get('DB_ADMIN_PASSWORD')
    if admin_password is None:
        admin_password = getpass.getpass('MySQL build account password: ')
    app_password = os.environ.get('DB_APP_PASSWORD') or getpass.getpass('MySQL application account password: ')

    def connect(owner=False):
        user = os.environ.get('DB_ADMIN_USER', 'root') if owner else db + '_app'
        connection = mysql.connector.connect(user=user, password=admin_password if owner else app_password, **settings)
        cursor = connection.cursor()
        cursor.execute("SET time_zone='+00:00'")
        cursor.execute("SET NAMES utf8mb4 COLLATE utf8mb4_0900_bin")
        cursor.close()
        return connection

    owner, app = connect(owner=True), connect()
    passed = 0

    def query(sql, params=(), conn=app):
        cursor = conn.cursor()
        cursor.execute(sql, params)
        rows = cursor.fetchall() if cursor.with_rows else []
        while cursor.nextset():
            if cursor.with_rows:
                cursor.fetchall()
        cursor.close()
        return rows

    def one(sql, params=(), conn=app):
        return query(sql, params, conn)[0][0]

    def login(account, conn=app):
        """Open a session the way the application does after verifying a password."""
        token = secrets.token_hex(32)
        call_raw('sp_open_session', account, token, 'UI', str(uuid.uuid4()), conn=conn)
        return token

    def call_raw(name, *values, conn=app):
        cursor = conn.cursor(dictionary=True)
        cursor.execute('CALL ' + name + '(' + ','.join(['%s'] * len(values)) + ')', values)
        rows = []
        while True:
            if cursor.with_rows:
                rows.extend(cursor.fetchall())
            if not cursor.nextset():
                break
        cursor.close()
        return rows

    def call(name, session, *values, conn=app, context=None):
        return call_raw(name, session, context or str(uuid.uuid4()), *values, conn=conn)

    def check(name, condition):
        nonlocal passed
        if not condition:
            raise AssertionError(name)
        passed += 1
        print('PASS ' + name)

    def reject(name, action, codes=(1644,), message=None):
        try:
            action()
        except mysql.connector.Error as exc:
            check(name, exc.errno in codes and (message is None or exc.msg == message))
        else:
            raise AssertionError(name + ' was accepted')

    def order(session, ref, lines, region='NJ', country='US', conn=app):
        return call('sp_place_order', session, ref, 'Recipient', '1 Sample Street', 'Sample City', region,
                    '07001', country, json.dumps(lines), conn=conn)[0]

    def action(session, order_id, code, inputs=None, conn=app):
        return call('sp_order_action', session, order_id, code, json.dumps(inputs or {}), conn=conn)[0]

    def history_rows():
        return one('SELECT (SELECT COUNT(*) FROM OrderHeaderHistory)+(SELECT COUNT(*) FROM OrderLineHistory)'
                   '+(SELECT COUNT(*) FROM InventoryHistory)+(SELECT COUNT(*) FROM ShipmentHistory)')

    def snapshot():
        return (query('SELECT OrderID,StatusCode FROM OrderHeader ORDER BY OrderID'),
                query('SELECT * FROM Inventory ORDER BY ProductID'),
                one('SELECT COUNT(*) FROM StockAdjustment'), history_rows())

    def rejections():
        return one('SELECT COUNT(*) FROM RejectedOperation')

    def last_rejection():
        return query('SELECT OperationName,AccountID,ErrorCode FROM RejectedOperation ORDER BY RejectionID DESC LIMIT 1')[0]

    try:
        admin, staff, staff2 = login(ADMIN), login(STAFF), login(STAFF2)
        customer, customer2 = login(CUSTOMER), login(CUSTOMER2)
        check('Fresh seed: five accounts, two shipped orders, $95',
              one('SELECT COUNT(*) FROM UserAccount') == 5 and one('SELECT COUNT(*) FROM OrderHeader') == 2
              and one('SELECT SUM(OrderValue) FROM v_shipped_order_value') == Decimal('95'))

        # Database permissions: the application can only read and call public procedures.
        reject('T-31 runtime direct update denied', lambda: query('UPDATE Inventory SET AvailableQuantity=999 WHERE ProductID=1'), (1142, 1143))
        reject('T-31 runtime cannot alter history', lambda: query("UPDATE OrderHeaderHistory SET StatusCode='PENDING'"), (1142, 1143))
        reject('T-31 runtime cannot delete history', lambda: query('DELETE FROM OrderHeaderHistory'), (1142, 1143))
        reject('T-31 private helper execute denied', lambda: query("CALL sp_log_rejection('x',1,'c',NULL,1,'45000','m')"), (1370,))
        reject('T-31 runtime cannot read session hashes', lambda: query('SELECT TokenHash FROM AppSession'), (1142,))

        # Identity comes from the database session, never from the caller.
        before = rejections()
        reject('T-52 forged session token rejected', lambda: call('sp_adjust_stock', secrets.token_hex(32), 1, '1', 'Forged', 'forged'),
               message='unauthenticated')
        check('T-52 forged attempt logged with an unknown actor',
              rejections() == before + 1 and last_rejection() == ('sp_adjust_stock', None, 'unauthenticated'))
        reject('T-52 a session cannot be used by another MySQL account',
               lambda: call('sp_adjust_stock', staff, 1, '1', 'Wrong system', 'wrong-system', conn=owner), message='unauthenticated')
        query('SET @audit_actor=1, @audit_source=%s', ('BUILD',))
        forged = call('sp_adjust_stock', staff, 2, '1', 'Session variables cannot be forged', 'forge-check')[0]
        check('T-53 presetting @audit_actor cannot change the recorded person',
              query("SELECT ChangedByAccountID,ChangeSource,ActingSystem FROM InventoryHistory WHERE ProductID=2 ORDER BY HistoryID DESC LIMIT 1")[0][:2] == (STAFF, 'UI')
              and one('SELECT @audit_actor') is None and forged['Replayed'] == 0)
        check('T-53 history records the system identity of the application',
              one('SELECT ActingSystem FROM InventoryHistory WHERE ProductID=2 ORDER BY HistoryID DESC LIMIT 1').startswith(db + '_app@'))

        # Entitlements are data.
        reject('T-07 administrator cannot adjust stock', lambda: call('sp_adjust_stock', admin, 1, '1', 'Invalid actor', 'forbidden'), message='forbidden')
        check('T-07 denied attempt logged against the administrator', last_rejection() == ('sp_adjust_stock', ADMIN, 'forbidden'))
        query("DELETE FROM RoleEntitlement WHERE RoleCode='STAFF' AND AssetType='PROCEDURE' AND AssetName='sp_adjust_stock'", conn=owner)
        reject('T-54 removing an entitlement row blocks the operation', lambda: call('sp_adjust_stock', staff, 1, '1', 'Revoked', 'revoked'), message='forbidden')
        query("INSERT INTO RoleEntitlement VALUES('STAFF','PROCEDURE','sp_adjust_stock','Adjust available stock with a reason and reference')", conn=owner)
        check('T-54 restoring the row allows it again', call('sp_adjust_stock', staff, 1, '1', 'Restored', 'restored')[0]['Replayed'] == 0)

        # Validation, including indicator domains.
        reject('T-03 normalized duplicate product code', lambda: call('sp_create_product', staff, ' p020 ', 'Duplicate', 'HOME_OFFICE', '1.00', '0.50', '3'), (1062,))
        reject('T-11 overprecision price', lambda: call('sp_create_product', staff, 'BADPRICE', 'Bad', 'HOME_OFFICE', '1.001', '0.50', '3'))
        reject('T-55 unknown category rejected', lambda: call('sp_create_product', staff, 'NEWCAT', 'Garden hose', 'GARDEN', '9.00', '4.00', '3'), message='invalid:category')
        query("INSERT INTO IndicatorValue(IndicatorName,IndicatorValue,Description,DisplayOrder) VALUES('PRODUCT_CATEGORY','GARDEN','Garden',90)", conn=owner)
        garden = call('sp_create_product', staff, 'NEWCAT', 'Garden hose', 'GARDEN', '9.00', '4.00', '3')[0]['ProductID']
        check('T-55 one INSERT makes a new category valid', one('SELECT CategoryCode FROM Product WHERE ProductID=%s', (garden,)) == 'GARDEN')
        check('T-16 a new product gets exactly one inventory row, at zero stock, and both rows are recorded in history',
              query('SELECT AvailableQuantity,LowStockThreshold FROM Inventory WHERE ProductID=%s', (garden,)) == [(0, 3)]
              and one('SELECT COUNT(*) FROM ProductHistory WHERE ProductID=%s', (garden,)) == 1
              and one('SELECT COUNT(*) FROM InventoryHistory WHERE ProductID=%s', (garden,)) == 1)
        reject('T-11 fractional stock adjustment', lambda: call('sp_adjust_stock', staff, 1, '1.5', 'Fraction', 'fraction'))
        reject('T-05 invalid boolean', lambda: call('sp_update_product', staff, 1, 'Lamp', 'HOME_OFFICE', '20.00', '11.00', '3', '2'))
        reject('T-04 blank product name', lambda: call('sp_create_product', staff, 'BLANK', ' ', 'HOME_OFFICE', '1', '1', '3'))
        reject('T-05 overlength text', lambda: call('sp_create_product', staff, 'LONG', 'x' * 151, 'HOME_OFFICE', '1', '1', '3'))

        # Stock adjustments and their references.
        initial = one('SELECT AvailableQuantity FROM Inventory WHERE ProductID=1')
        first = call('sp_adjust_stock', staff, 1, '2', 'Count correction', 'test-adjust')[0]
        counts = (one('SELECT COUNT(*) FROM StockAdjustment'), history_rows())
        replay = call('sp_adjust_stock', staff, 1, '2', 'Count correction', 'test-adjust')[0]
        check('T-17/T-33 adjustment replay is unchanged',
              first['BeforeQuantity'] == initial and first['AfterQuantity'] == initial + 2 and replay['Replayed'] == 1
              and replay['WarningCode'] == 'warning:replayed' and (one('SELECT COUNT(*) FROM StockAdjustment'), history_rows()) == counts)
        reject('T-34 changed adjustment reference', lambda: call('sp_adjust_stock', staff, 1, '3', 'Count correction', 'test-adjust'), message='conflict:reference')
        reject('T-34 NULL product cannot replay adjustment', lambda: call('sp_adjust_stock', staff, None, '2', 'Count correction', 'test-adjust'))
        call('sp_adjust_stock', staff2, 1, '1', 'Other staff', 'test-adjust')
        check('T-35 adjustment reference is scoped', one("SELECT COUNT(*) FROM StockAdjustment WHERE AdjustmentReference='test-adjust'") == 2)
        reject('T-18 negative stock', lambda: call('sp_adjust_stock', staff, 1, '-9999', 'Invalid', 'negative'), message='invalid:stock_range')
        check('T-17 adjustment reason is stored in the inventory history',
              one("SELECT ChangeReason FROM InventoryHistory WHERE ProductID=1 ORDER BY HistoryID DESC LIMIT 1") == 'Stock adjustment test-adjust: Other staff')

        # Order acceptance.
        before = snapshot()
        reject('T-12 empty order', lambda: order(customer, 'empty', []))
        reject('T-13 duplicate product', lambda: order(customer, 'duplicate', [{'product_id': 1, 'quantity': 1}, {'product_id': 1, 'quantity': 2}]))
        reject('T-11 fractional quantity', lambda: order(customer, 'fractional', [{'product_id': 1, 'quantity': 1.5}]))
        reject('T-56 region outside the REGION_US domain', lambda: order(customer, 'bad-region', [{'product_id': 1, 'quantity': 1}], region='ZZ'), message='invalid:region')
        reject('T-56 country outside the COUNTRY domain', lambda: order(customer, 'bad-country', [{'product_id': 1, 'quantity': 1}], country='XX'), message='invalid:country')
        reject('T-14/T-19 later line failure', lambda: order(customer, 'rollback', [{'product_id': 1, 'quantity': 1}, {'product_id': 2, 'quantity': 9999}]), message='conflict:insufficient_stock')
        check('T-19 entire failed order and its history rolled back', snapshot() == before)
        reject('T-57 staff cannot place an order', lambda: order(staff, 'staff-order', [{'product_id': 1, 'quantity': 1}]), message='forbidden')
        result = order(customer, 'retryable', [{'product_id': 1, 'quantity': 2}, {'product_id': 2, 'quantity': 1}])
        oid = result['OrderID']
        check('T-10 accepted $55 order', result['OrderValue'] == Decimal('55') and result['InitialStatus'] == 'PENDING')
        check('T-10 accepted unit cost copied from the product',
              query('SELECT AcceptedUnitCost FROM OrderLine WHERE OrderID=%s ORDER BY LineNumber', (oid,)) == [(Decimal('11.00'),), (Decimal('7.50'),)])
        check('T-10 submission time comes from the database clock',
              abs((one('SELECT SubmittedAt FROM OrderHeader WHERE OrderID=%s', (oid,)) - one('SELECT UTC_TIMESTAMP(6)')).total_seconds()) < 60)
        call('sp_update_product', staff, 1, 'Renamed Lamp', 'HOME_OFFICE', '21.00', '12.00', '3', '1')
        before = snapshot()
        replay = order(customer, 'retryable', [{'product_id': 2, 'quantity': 1}, {'product_id': 1, 'quantity': 2}])
        check('T-15/T-33 replay uses accepted price and unordered lines',
              replay['OrderID'] == oid and replay['OrderValue'] == Decimal('55') and replay['Replayed'] == 1 and snapshot() == before)
        reject('T-34 changed order reference', lambda: order(customer, 'retryable', [{'product_id': 1, 'quantity': 1}]), message='conflict:reference')

        # The workflow, driven by WorkflowTransition and FormField rows.
        reject('T-22 skip readiness', lambda: action(staff, oid, 'DISPATCH', {'carrier': 'UPS', 'tracking_number': 'TRACK'}), message='conflict:status')
        reject('T-58 customer cannot take a staff action', lambda: action(customer, oid, 'MARK_READY'), message='forbidden:transition')
        reject('T-58 unknown action rejected', lambda: action(staff, oid, 'TELEPORT'), message='conflict:status')
        stock = query('SELECT * FROM Inventory ORDER BY ProductID')
        ready = action(staff, oid, 'MARK_READY')
        check('T-21 marking an order ready changes its status and history, and not the stock',
              ready['StatusCode'] == 'READY_TO_SHIP' and one('SELECT StatusCode FROM OrderHeader WHERE OrderID=%s', (oid,)) == 'READY_TO_SHIP'
              and query('SELECT StatusCode,ChangedByAccountID FROM OrderHeaderHistory WHERE OrderID=%s ORDER BY HistoryID DESC LIMIT 1', (oid,)) == [('READY_TO_SHIP', STAFF)]
              and query('SELECT * FROM Inventory ORDER BY ProductID') == stock)
        reject('T-59 dispatch form requires a tracking number', lambda: action(staff, oid, 'DISPATCH', {'carrier': 'UPS'}), message='invalid:tracking_number')
        reject('T-59 dispatch form rejects fields it does not define', lambda: action(staff, oid, 'DISPATCH', {'carrier': 'UPS', 'tracking_number': 'T', 'note': 'x'}), message='invalid:unknown_field')
        reject('T-59 carrier must come from the CARRIER domain', lambda: action(staff, oid, 'DISPATCH', {'carrier': 'PIGEON', 'tracking_number': 'T'}), message='invalid:carrier')
        reject('T-25 the dispatch form has no time field, so a caller cannot supply the dispatch time',
               lambda: action(staff, oid, 'DISPATCH', {'carrier': 'UPS', 'tracking_number': 'TRACK', 'dispatched_at': '2020-01-01 00:00:00'}),
               message='invalid:unknown_field')
        stock = query('SELECT * FROM Inventory ORDER BY ProductID')
        shipped = action(staff, oid, 'DISPATCH', {'carrier': 'UPS', 'tracking_number': 'TRACK'})
        check('T-23 trigger ships without stock change',
              shipped['StatusCode'] == 'SHIPPED' and one('SELECT StatusCode FROM OrderHeader WHERE OrderID=%s', (oid,)) == 'SHIPPED'
              and query('SELECT * FROM Inventory ORDER BY ProductID') == stock)
        check('T-25 the dispatch time comes from the database clock',
              abs((one('SELECT DispatchedAt FROM Shipment WHERE OrderID=%s', (oid,)) - one('SELECT UTC_TIMESTAMP(6)')).total_seconds()) < 60)
        reject('T-24 duplicate shipment', lambda: action(staff, oid, 'DISPATCH', {'carrier': 'UPS', 'tracking_number': 'TRACK'}), message='conflict:status')
        reject('T-28 shipped cancellation', lambda: action(staff, oid, 'CANCEL', {'reason': 'Invalid'}), message='conflict:status')
        dispatched = one('SELECT DispatchedAt FROM Shipment WHERE OrderID=%s', (oid,))
        action(staff, oid, 'CORRECT_TRACKING', {'carrier': 'UPS', 'tracking_number': 'CORRECTED', 'reason': 'Tracking typo'})
        check('T-29 tracking correction retains dispatch time and records the reason',
              one('SELECT DispatchedAt FROM Shipment WHERE OrderID=%s', (oid,)) == dispatched
              and one("SELECT ChangeReason FROM ShipmentHistory WHERE OrderID=%s ORDER BY HistoryID DESC LIMIT 1", (oid,)) == 'Tracking typo')
        # History IDs are per table, so the events are compared as a set rather than in ID order.
        grid = query("SELECT TableName,Attribute,OldValue,NewValue,ChangedByAccountID,ChangeSource FROM v_audit_grid "
                     "WHERE RootEntity='Order' AND RootID=%s AND Attribute IN ('StatusCode','TrackingNumber')", (oid,))
        expected = [('OrderHeader', 'StatusCode', None, 'PENDING', CUSTOMER, 'UI'),
                    ('OrderHeader', 'StatusCode', 'PENDING', 'READY_TO_SHIP', STAFF, 'UI'),
                    ('Shipment', 'TrackingNumber', None, 'TRACK', STAFF, 'UI'),
                    ('OrderHeader', 'StatusCode', 'READY_TO_SHIP', 'SHIPPED', STAFF, 'UI'),
                    ('Shipment', 'TrackingNumber', 'TRACK', 'CORRECTED', STAFF, 'UI')]
        check('T-49 audit grid shows the whole lifecycle with both identities',
              sorted(map(tuple, grid), key=repr) == sorted(expected, key=repr))
        check('T-49 customer timeline shows statuses only',
              query('SELECT StatusCode FROM v_order_status_timeline WHERE OrderID=%s ORDER BY HistoryID', (oid,)) == [('PENDING',), ('READY_TO_SHIP',), ('SHIPPED',)])

        stock = query('SELECT * FROM Inventory ORDER BY ProductID')
        cancel = order(customer, 'cancel', [{'product_id': 1, 'quantity': 2}])['OrderID']
        reject('T-59 cancellation requires a reason', lambda: action(staff, cancel, 'CANCEL', {}), message='invalid:reason')
        action(staff, cancel, 'CANCEL', {'reason': 'Customer requested correction'})
        check('T-26 cancellation restores stock', query('SELECT * FROM Inventory ORDER BY ProductID') == stock)
        before = snapshot()
        reject('T-27 repeat cancellation', lambda: action(staff, cancel, 'CANCEL', {'reason': 'Again'}), message='conflict:status')
        check('T-27 no repeated stock or history change', snapshot() == before)
        reject('T-60 status guard blocks a direct status change outside the workflow',
               lambda: query("UPDATE OrderHeader SET StatusCode='PENDING',CancellationReason=NULL,CancelledAt=NULL WHERE OrderID=%s", (cancel,), conn=owner),
               message='conflict:transition')

        # Workflow as data: one UPDATE enables customer self-cancel, with no code change.
        pending = order(customer, 'self-cancel', [{'product_id': 2, 'quantity': 1}])['OrderID']
        reject('T-61 customer self-cancel is off by default', lambda: action(customer, pending, 'CANCEL', {'reason': 'Changed my mind'}), message='forbidden:transition')
        query("UPDATE WorkflowTransition SET IsActive=1 WHERE ActionCode='CANCEL' AND RoleCode='CUSTOMER'", conn=owner)
        reject('T-61 a customer cannot act on another customer\'s order', lambda: action(customer2, pending, 'CANCEL', {'reason': 'Not mine'}), message='not_found:order')
        check('T-61 activating the transition row lets the customer cancel',
              action(customer, pending, 'CANCEL', {'reason': 'Changed my mind'})['StatusCode'] == 'CANCELLED')
        query("UPDATE WorkflowTransition SET IsActive=0 WHERE ActionCode='CANCEL' AND RoleCode='CUSTOMER'", conn=owner)

        # Failed operations roll back completely, yet still leave evidence.
        query("CREATE TRIGGER test_history_failure BEFORE INSERT ON OrderLineHistory FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='test:history_failure'", conn=owner)
        before, logged = snapshot(), rejections()
        try:
            reject('T-20 history write failure', lambda: order(customer, 'history-fail', [{'product_id': 1, 'quantity': 1}]), message='test:history_failure')
        finally:
            query('DROP TRIGGER test_history_failure', conn=owner)
        check('T-20 history failure rolls back the business data', snapshot() == before)
        check('T-62 the failed attempt survives the rollback in RejectedOperation',
              rejections() == logged + 1 and last_rejection() == ('sp_place_order', CUSTOMER, 'test:history_failure'))
        success = order(customer, 'history-fail', [{'product_id': 1, 'quantity': 1}])
        check('T-36 failed reference can be retried', success['Replayed'] == 0)

        # Concurrency: two customers compete for the last unit of a new product.
        product = call('sp_create_product', staff, 'LAST', 'Last unit', 'TOYS', '1.00', '0.40', '0')[0]['ProductID']
        call('sp_adjust_stock', staff, product, '1', 'Concurrency fixture', 'last-stock')
        barrier = Barrier(2)

        def compete(session):
            connection = connect()
            try:
                barrier.wait(timeout=10)
                try:
                    order(session, 'same-reference', [{'product_id': product, 'quantity': 1}], conn=connection)
                    return 'accepted'
                except mysql.connector.Error as exc:
                    if exc.errno == 1644 and exc.msg == 'conflict:insufficient_stock':
                        return 'rejected'
                    raise
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(compete, [customer, customer2]))
        check('T-37 competing orders cannot oversell',
              sorted(results) == ['accepted', 'rejected'] and one('SELECT AvailableQuantity FROM Inventory WHERE ProductID=%s', (product,)) == 0)

        raced = order(customer, 'terminal-race', [{'product_id': 1, 'quantity': 1}])['OrderID']
        action(staff, raced, 'MARK_READY')
        barrier = Barrier(2)

        def terminal(kind):
            connection = connect()
            try:
                barrier.wait(timeout=10)
                try:
                    if kind == 'dispatch':
                        action(staff, raced, 'DISPATCH', {'carrier': 'UPS', 'tracking_number': 'RACE'}, conn=connection)
                    else:
                        action(staff2, raced, 'CANCEL', {'reason': 'Race fixture'}, conn=connection)
                    return 'accepted'
                except mysql.connector.Error as exc:
                    if exc.errno == 1644 and exc.msg == 'conflict:status':
                        return 'rejected'
                    raise
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(terminal, ['dispatch', 'cancel']))
        check('T-39 dispatch and cancellation serialize', sorted(results) == ['accepted', 'rejected'])

        # Two staff members adjust the same product at the same moment: neither change is lost.
        start = one('SELECT AvailableQuantity FROM Inventory WHERE ProductID=2')
        barrier = Barrier(2)

        def adjust(job):
            session, change, reference = job
            connection = connect()
            try:
                barrier.wait(timeout=10)
                return call('sp_adjust_stock', session, 2, change, 'Concurrent count', reference, conn=connection)[0]
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(adjust, [(staff, '3', 'concurrent-a'), (staff2, '4', 'concurrent-b')]))
        check('T-38 concurrent stock adjustments keep both changes',
              one('SELECT AvailableQuantity FROM Inventory WHERE ProductID=2') == start + 7
              and one("SELECT COUNT(*) FROM StockAdjustment WHERE AdjustmentReference IN ('concurrent-a','concurrent-b')") == 2)

        # A lock timeout in the middle of an order: the first line is written, the second line's stock row is held.
        def held_stock(product):
            locker = connect(owner=True)
            locker.start_transaction()
            query('SELECT AvailableQuantity FROM Inventory WHERE ProductID=%s FOR UPDATE', (product,), conn=locker)
            return locker

        def wait_for_lock(connection):
            for _ in range(100):
                if one("SELECT COUNT(*) FROM information_schema.INNODB_TRX WHERE trx_mysql_thread_id=%s AND trx_state='LOCK WAIT'",
                       (connection.connection_id,), conn=owner):
                    return
                time.sleep(0.1)
            raise AssertionError('the operation never waited for the held row')

        locker, impatient = held_stock(2), connect()
        query('SET SESSION innodb_lock_wait_timeout=1', conn=impatient)
        before, logged = snapshot(), rejections()
        try:
            reject('T-38 an order whose second line cannot get its stock row in time is stopped',
                   lambda: order(customer, 'lock-timeout', [{'product_id': 1, 'quantity': 1}, {'product_id': 2, 'quantity': 1}], conn=impatient), (1205,))
        finally:
            locker.rollback()
            locker.close()
            impatient.close()
        check('T-38 the timed-out order left nothing behind, and the attempt is logged',
              snapshot() == before and rejections() == logged + 1 and last_rejection() == ('sp_place_order', CUSTOMER, 'mysql:1205'))

        # A retry that arrives while the first attempt is still running waits for it, then returns its result.
        lines = [{'product_id': 2, 'quantity': 1}]
        start = one('SELECT AvailableQuantity FROM Inventory WHERE ProductID=2')
        locker, first_connection, retry_connection = held_stock(2), connect(), connect()
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(order, customer, 'in-flight', lines, conn=first_connection)
                wait_for_lock(first_connection)
                retry = pool.submit(order, customer, 'in-flight', lines, conn=retry_connection)
                wait_for_lock(retry_connection)
                locker.rollback()
                first, retry = first.result(timeout=30), retry.result(timeout=30)
        finally:
            locker.close()
            first_connection.close()
            retry_connection.close()
        check('T-43 a retry sent while the first attempt is still running returns the same order, never a second one',
              first['Replayed'] == 0 and retry['OrderID'] == first['OrderID'] and retry['Replayed'] == 1
              and one("SELECT COUNT(*) FROM OrderHeader WHERE SubmissionReference='in-flight'") == 1
              and one('SELECT AvailableQuantity FROM Inventory WHERE ProductID=2') == start - 1)

        # Terminating a session must roll back its business and history writes together.
        victim = connect(owner=True)
        before = snapshot()
        victim.start_transaction()
        query('SELECT AvailableQuantity FROM Inventory WHERE ProductID=1 FOR UPDATE', conn=victim)
        query('UPDATE Inventory SET AvailableQuantity=AvailableQuantity+1 WHERE ProductID=1', conn=victim)
        query('KILL CONNECTION ' + str(victim.connection_id), conn=owner)
        try:
            victim.close()
        except mysql.connector.Error:
            pass
        query('START TRANSACTION', conn=owner)
        query('SELECT AvailableQuantity FROM Inventory WHERE ProductID=1 FOR UPDATE', conn=owner)
        query('COMMIT', conn=owner)
        check('T-32 session termination rolls back stock and history', snapshot() == before)

        # Constraint probes with the build identity, only in this disposable database.
        reject('T-01 primary key', lambda: query("INSERT INTO Role VALUES('CUSTOMER','Duplicate',1)", conn=owner), (1062,))
        reject('T-02 foreign key', lambda: query('INSERT INTO Inventory VALUES(4294967295,0,0)', conn=owner), (1452,))
        reject('T-04 NOT NULL', lambda: query('UPDATE Product SET ProductName=NULL WHERE ProductID=1', conn=owner), (1048,))
        reject('T-05 CHECK', lambda: query('UPDATE Inventory SET AvailableQuantity=-1 WHERE ProductID=1', conn=owner), (3819,))
        reject('T-63 history cannot be edited even by the build account',
               lambda: query("UPDATE OrderHeaderHistory SET StatusCode='CANCELLED' WHERE OrderID=1", conn=owner), message='forbidden:history_is_append_only')
        reject('T-63 history cannot be deleted even by the build account',
               lambda: query('DELETE FROM OrderHeaderHistory WHERE OrderID=1', conn=owner), message='forbidden:history_is_append_only')

        # Accounts, deactivation and sign-out.
        roles = ('ADMINISTRATOR', 'STAFF', 'CUSTOMER')
        created = [call('sp_create_account', admin, 'new-' + role.lower(), 'New ' + role.title(), 'new-' + role.lower() + '@example.invalid',
                        'not-a-real-hash', role, 'New Customer' if role == 'CUSTOMER' else None)[0]['AccountID'] for role in roles]
        marks = ','.join(['%s'] * len(created))
        check('T-06 the administrator creates one account for each role, and only the customer account gets a customer profile',
              query('SELECT RoleCode FROM UserAccount WHERE AccountID IN (%s) ORDER BY AccountID' % marks, created) == [(r,) for r in roles]
              and [one('SELECT COUNT(*) FROM Customer WHERE CustomerID=%s', (a,)) for a in created] == [0, 0, 1])
        check('T-06 each new account and the customer profile are recorded in history',
              one('SELECT COUNT(*) FROM UserAccountHistory WHERE AccountID IN (%s)' % marks, created) == 3
              and one('SELECT COUNT(*) FROM CustomerHistory WHERE CustomerID=%s', (created[2],)) == 1)
        staff2_page = login(STAFF2)
        call('sp_update_account', admin, STAFF2, 'Second Staff', 'staff2@example.invalid', '0', None)
        reject('T-08 inactive staff cannot mutate', lambda: call('sp_adjust_stock', staff2, 1, '1', 'Inactive', 'inactive'), message='unauthenticated')
        reject('T-08 deactivation ends an already open page', lambda: call_raw('sp_session_info', staff2_page), message='unauthenticated')
        call('sp_update_account', admin, STAFF2, 'Second Staff', 'staff2@example.invalid', '01', None)
        check('Activation history uses the normalized boolean',
              query("SELECT IsActive FROM UserAccountHistory WHERE AccountID=3 ORDER BY HistoryID DESC LIMIT 2") == [(1,), (0,)])
        check('T-64 session info returns the signed-in person', call_raw('sp_session_info', customer)[0]['LoginName'] == 'customer')
        call_raw('sp_close_session', customer2)
        reject('T-64 a signed-out token cannot be used again', lambda: order(customer2, 'after-sign-out', [{'product_id': 1, 'quantity': 1}]), message='unauthenticated')

        # An upgrade in place: a column added to an audited table reaches its history table, triggers and audit views
        # through the history table generator, and the history already recorded is kept.
        generator = [sys.executable, str(Path(__file__).resolve().parents[1] / 'database/01_schema/060_history_tables.py'), '--database', db]
        environment = dict(os.environ, DB_ADMIN_PASSWORD=admin_password)
        versions = one('SELECT COUNT(*) FROM ProductHistory')
        query('ALTER TABLE Product ADD COLUMN WeightGrams INT UNSIGNED NULL', conn=owner)
        applied = subprocess.run(generator + ['--apply'], env=environment, capture_output=True, text=True)
        again = subprocess.run(generator, env=environment, capture_output=True, text=True)
        check('T-94 one generator run adds the new column to the history table, its triggers and the audit views; a second run finds nothing to do',
              applied.returncode == 0 and 'already up to date' in again.stdout
              and one("SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME='ProductHistory' "
                      "AND COLUMN_NAME='WeightGrams'", (db,)) == 1)
        query("SET @audit_source='MANUAL', @audit_reason='Weight recorded after the upgrade'", conn=owner)
        query('UPDATE Product SET WeightGrams=850 WHERE ProductID=1', conn=owner)
        check('T-94 the recorded history survives the upgrade, and the next change records the new column',
              one('SELECT COUNT(*) FROM ProductHistory') == versions + 1
              and one("SELECT NewValue FROM v_audit_grid WHERE RootEntity='Product' AND RootID=1 AND Attribute='WeightGrams'") == '850')

        # History integrity across every audited table, using the catalog like the build does.
        problems = []
        for (table,) in query('SELECT TableName FROM AuditedTable WHERE IsActive=1', conn=owner):
            keys = [r[0] for r in query("SELECT COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
                                        "AND CONSTRAINT_NAME='PRIMARY' ORDER BY ORDINAL_POSITION", (db, table), conn=owner)]
            cols = [r[0] for r in query("SELECT COLUMN_NAME FROM information_schema.COLUMNS c WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s AND NOT EXISTS "
                                        "(SELECT 1 FROM AuditExcludedColumn x WHERE x.TableName=c.TABLE_NAME AND x.ColumnName=c.COLUMN_NAME)",
                                        (db, table), conn=owner)]
            join = ' AND '.join('h.`%s`=t.`%s`' % (k, k) for k in keys)
            equal = ' AND '.join('CAST(h.`%s` AS BINARY) <=> CAST(t.`%s` AS BINARY)' % (c, c) for c in cols)
            missing = one('SELECT COUNT(*) FROM `%s` t WHERE NOT EXISTS (SELECT 1 FROM `%sHistory` h WHERE %s AND h.ValidTo IS NULL AND %s)'
                          % (table, table, join, equal), conn=owner)
            if missing:
                problems.append(table)
        check('T-65 every live row matches its open history version', problems == [])
        check('T-65 the LAG grid and the pointer grid agree', one('SELECT COUNT(*) FROM v_audit_grid') == one('SELECT COUNT(*) FROM v_audit_grid_lag'))
        check('Final required-child and shipment consistency',
              one("SELECT COUNT(*) FROM OrderHeader h LEFT JOIN Shipment s ON s.OrderID=h.OrderID WHERE (h.StatusCode='SHIPPED')<>(s.OrderID IS NOT NULL)") == 0
              and one('SELECT COUNT(*) FROM OrderHeader h WHERE NOT EXISTS(SELECT 1 FROM OrderLine l WHERE l.OrderID=h.OrderID)') == 0)
        check('Final stock reconciliation: adjustments minus units on orders that were not cancelled',
              one('SELECT COUNT(*) FROM Inventory i WHERE i.AvailableQuantity <> '
                  'COALESCE((SELECT SUM(a.QuantityChange) FROM StockAdjustment a WHERE a.ProductID=i.ProductID),0) - '
                  "COALESCE((SELECT SUM(l.Quantity) FROM OrderLine l JOIN OrderHeader h ON h.OrderID=l.OrderID WHERE l.ProductID=i.ProductID AND h.StatusCode<>'CANCELLED'),0)") == 0)
        print(f'{passed} checks passed on MySQL ' + one('SELECT VERSION()') + ' at ' + datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'))
    finally:
        app.close()
        owner.close()


if __name__ == '__main__':
    main()
