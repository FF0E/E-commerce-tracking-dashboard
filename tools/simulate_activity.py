#!/usr/bin/env python3
"""Simulate intraday activity through the public procedures, for demos and the intraday sweep.

It acts for fictional customers and staff the same way the web application does: it opens a
database session for each person (change source BATCH), then places orders, marks orders ready,
dispatches, cancels, and restocks low products. Every change goes through the procedures, so it is
validated, audited, and appears in the history tables and the audit trail.

A small share of the activity collides the way real users do: a second staff member acts on an order
another one has just handled (stale screen), or a customer asks for more units than are in stock. The
database rejects those attempts and records them in RejectedOperation, so that screen has real rows.

    python3 tools/simulate_activity.py --database ecommerce_demo --orders 40
    python3 tools/simulate_activity.py --database ecommerce_demo --minutes 10 --per-minute 6

It connects with the application's MySQL account (DB_APP_PASSWORD).
"""
import argparse
import getpass
import json
import os
import random
import re
import secrets
import time
import uuid

import mysql.connector


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--database', required=True)
    parser.add_argument('--orders', type=int, help='Place this many orders as fast as possible, then stop.')
    parser.add_argument('--minutes', type=float, default=2.0, help='Otherwise run for this long...')
    parser.add_argument('--per-minute', type=float, default=6.0, help='...placing about this many orders a minute.')
    parser.add_argument('--seed', type=int)
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,19}', args.database):
        raise SystemExit('Database name must start with a letter and use at most 20 letters, digits or underscores.')
    rng = random.Random(args.seed)
    host = os.environ.get('DB_HOST', '127.0.0.1')
    settings = dict(host=host, port=int(os.environ.get('DB_PORT', '3306')), database=args.database,
                    user=args.database + '_app', autocommit=True)
    if host not in ('127.0.0.1', 'localhost', '::1'):
        settings.update(ssl_ca=os.environ['DB_SSL_CA'], ssl_verify_cert=True, ssl_verify_identity=True)
    password = os.environ.get('DB_APP_PASSWORD') or getpass.getpass('MySQL application account password: ')
    conn = mysql.connector.connect(password=password, **settings)

    def rows(sql, params=()):
        cur = conn.cursor(dictionary=True)
        cur.execute(sql, params)
        result = cur.fetchall()
        cur.close()
        return result

    def call(name, *values):
        cur = conn.cursor(dictionary=True)
        cur.execute('CALL %s(%s)' % (name, ','.join(['%s'] * len(values))), values)
        result = []
        while True:
            if cur.with_rows:
                result.extend(cur.fetchall())
            if not cur.nextset():
                break
        cur.close()
        return result

    sessions = {}

    def session_for(account):
        if account not in sessions:
            token = secrets.token_hex(32)
            call('sp_open_session', account, token, 'BATCH', str(uuid.uuid4()))
            sessions[account] = token
        return sessions[account]

    staff = [r['AccountID'] for r in rows("SELECT AccountID FROM UserAccount WHERE RoleCode='STAFF' AND IsActive=1")]
    customers = [r['AccountID'] for r in rows(
        "SELECT u.AccountID FROM UserAccount u JOIN Customer c ON c.CustomerID=u.AccountID WHERE u.IsActive=1 ORDER BY RAND() LIMIT 300")]
    addresses = {r['CustomerID']: r for r in rows(
        "SELECT h.CustomerID, h.RecipientName, h.StreetAddress, h.City, h.Region, h.PostalCode, h.Country FROM OrderHeader h "
        "JOIN (SELECT CustomerID, MAX(OrderID) AS OrderID FROM OrderHeader GROUP BY CustomerID) m ON m.OrderID=h.OrderID")}
    done = {'orders placed': 0, 'orders rejected': 0, 'marked ready': 0, 'dispatched': 0, 'cancelled': 0, 'restocked': 0,
            'collisions rejected': 0}
    carriers = [r['IndicatorValue'] for r in rows("SELECT IndicatorValue FROM IndicatorValue WHERE IndicatorName='CARRIER' AND IsActive=1")]

    def place_order():
        customer = rng.choice(customers)
        address = addresses.get(customer) or {'RecipientName': 'Demo Recipient', 'StreetAddress': '1 Demo Street', 'City': 'Newark',
                                              'Region': 'NJ', 'PostalCode': '07102', 'Country': 'US'}
        stock = rows('SELECT p.ProductID, i.AvailableQuantity, i.LowStockThreshold FROM Product p JOIN Inventory i ON i.ProductID=p.ProductID '
                     'WHERE p.IsActive=1 AND i.AvailableQuantity > i.LowStockThreshold + 3 ORDER BY RAND() LIMIT 3')
        lines = [{'product_id': s['ProductID'], 'quantity': rng.choice((1, 1, 1, 2))} for s in stock[:rng.choice((1, 1, 2, 3))]]
        if not lines:
            return
        if rng.random() < 0.02:
            lines[0]['quantity'] = stock[0]['AvailableQuantity'] + rng.randint(1, 20)  # more than is in stock
        try:
            call('sp_place_order', session_for(customer), str(uuid.uuid4()), 'sim-' + uuid.uuid4().hex[:12], address['RecipientName'],
                 address['StreetAddress'], address['City'], address['Region'], address['PostalCode'], address['Country'], json.dumps(lines))
            done['orders placed'] += 1
        except mysql.connector.Error:
            done['orders rejected'] += 1

    def work_queue():
        worker = rng.choice(staff)
        who = session_for(worker)
        for order in rows("SELECT OrderID FROM OrderHeader WHERE StatusCode='PENDING' ORDER BY SubmittedAt LIMIT 2"):
            if rng.random() < 0.06:
                try_action(who, order['OrderID'], 'CANCEL', {'reason': 'Customer requested cancellation'}, 'cancelled')
            elif try_action(who, order['OrderID'], 'MARK_READY', {}, 'marked ready') and len(staff) > 1 and rng.random() < 0.04:
                # A colleague still has the order open as PENDING and presses the same button.
                colleague = session_for(rng.choice([s for s in staff if s != worker]))
                try_action(colleague, order['OrderID'], 'MARK_READY', {}, 'marked ready')
        for order in rows("SELECT OrderID FROM OrderHeader WHERE StatusCode='READY_TO_SHIP' ORDER BY SubmittedAt LIMIT 2"):
            try_action(who, order['OrderID'], 'DISPATCH',
                       {'carrier': rng.choice(carriers), 'tracking_number': 'SIM' + uuid.uuid4().hex[:14].upper()}, 'dispatched')
        # A delivery arrives now and then, and only while several products are waiting for one, so the
        # low stock list never empties during a demo (simulated orders never take stock below a threshold).
        low = rows('SELECT ProductID, LowStockThreshold FROM v_low_stock ORDER BY AvailableQuantity')
        if len(low) > 5 and rng.random() < 0.1:
            try:
                call('sp_adjust_stock', who, str(uuid.uuid4()), low[0]['ProductID'], str(low[0]['LowStockThreshold'] * 4 + 20),
                     'Supplier delivery', 'sim-restock-' + uuid.uuid4().hex[:10])
                done['restocked'] += 1
            except mysql.connector.Error:
                pass

    def try_action(session, order, code, inputs, label):
        try:
            call('sp_order_action', session, str(uuid.uuid4()), order, code, json.dumps(inputs))
            done[label] += 1
            return True
        except mysql.connector.Error as error:
            if 'conflict:' in str(error):
                done['collisions rejected'] += 1
            return False

    started = time.monotonic()
    try:
        if args.orders:
            for i in range(args.orders):
                place_order()
                if i % 3 == 0:
                    work_queue()
        else:
            interval = 60.0 / args.per_minute
            while time.monotonic() - started < args.minutes * 60:
                place_order()
                if rng.random() < 0.5:
                    work_queue()
                time.sleep(rng.uniform(0.5, 1.5) * interval)
    finally:
        for token in sessions.values():
            call('sp_close_session', token)
        conn.close()
    print('Simulated activity in %.0f s: ' % (time.monotonic() - started) + ', '.join('%s %d' % item for item in done.items()))


if __name__ == '__main__':
    main()
