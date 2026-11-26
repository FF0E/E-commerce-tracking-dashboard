#!/usr/bin/env python3
"""Load a realistic volume of fictional history into a freshly built database.

The default load is 2,000 customers, 240 products and 120,000 orders spread over the last 18 months,
ending now. Daily volume grows over time, rises on weekends and peaks in late November and December.
Older orders are mostly shipped, about six percent are cancelled, and the last few days still have
pending and ready-to-ship orders, so the dashboard and grids have real work to show.

This is a historical backfill, not live traffic. It writes directly to the tables with the build
account, because 120,000 procedure calls would take far longer, and it labels every history row
ChangeSource = 'BACKFILL'. Business dates (SubmittedAt, DispatchedAt, CancelledAt) are historical;
history times are the moment of the load, because history always uses the database clock.
Stock stays consistent: every unit comes from a StockAdjustment (opening stock and supplier
deliveries), and available stock equals adjustments minus units on orders that were not cancelled.

    python3 tools/generate_data.py --database ecommerce_demo
    python3 tools/generate_data.py --database ecommerce_demo --orders 20000 --evidence docs/evidence/data-generation.txt
"""
import argparse
import bisect
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import getpass
import math
import os
import random
import re
import time
import uuid

import mysql.connector

CATEGORIES = {
    'HOME_OFFICE': ((12, 260), ['Ergonomic', 'Compact', 'Adjustable', 'Deluxe', 'Classic', 'Modern', 'Executive', 'Slim', 'Premium', 'Essential'],
                    ['Desk Lamp', 'Office Chair', 'Monitor Stand', 'Notebook Set', 'Desk Organizer', 'Filing Cabinet', 'Whiteboard', 'Paper Shredder', 'Desk Mat', 'Pen Set']),
    'ELECTRONICS': ((9, 320), ['Wireless', 'Portable', 'Smart', 'Bluetooth', 'USB-C', 'Noise-Cancelling', 'Rechargeable', 'Ultra', 'Mini', 'Pro'],
                    ['Headphones', 'Speaker', 'Charger', 'Power Bank', 'Webcam', 'Keyboard', 'Mouse', 'Hub', 'Cable', 'Earbuds']),
    'KITCHEN': ((8, 180), ['Stainless', 'Nonstick', 'Ceramic', 'Cast Iron', 'Bamboo', 'Glass', 'Copper', 'Electric', 'Insulated', 'Silicone'],
                ['Frying Pan', 'Knife Set', 'Cutting Board', 'Kettle', 'Coffee Maker', 'Mixing Bowls', 'Blender', 'Toaster', 'Water Bottle', 'Spatula Set']),
    'OUTDOOR': ((15, 400), ['Waterproof', 'Lightweight', 'Folding', 'Solar', 'Heavy-Duty', 'Insulated', 'Camping', 'Trail', 'Compact', 'All-Weather'],
                ['Tent', 'Backpack', 'Lantern', 'Camping Chair', 'Cooler', 'Hammock', 'Sleeping Bag', 'Flashlight', 'Hiking Poles', 'Grill']),
    'APPAREL': ((10, 120), ['Cotton', 'Merino', 'Fleece', 'Denim', 'Linen', 'Thermal', 'Rain', 'Running', 'Classic', 'Slim-Fit'],
                ['T-Shirt', 'Hoodie', 'Jacket', 'Socks', 'Jeans', 'Cap', 'Scarf', 'Gloves', 'Shorts', 'Sweater']),
    'TOYS': ((8, 150), ['Wooden', 'Magnetic', 'Classic', 'Junior', 'Deluxe', 'Educational', 'Remote Control', 'Glow-in-the-Dark', 'Travel', 'Family'],
             ['Puzzle', 'Building Blocks', 'Board Game', 'Train Set', 'Card Game', 'Kite', 'Plush Bear', 'Science Kit', 'Drone', 'Art Set']),
    'BEAUTY': ((5, 60), ['Organic', 'Hydrating', 'Gentle', 'Daily', 'Vitamin C', 'Herbal', 'Unscented', 'Soothing', 'Revitalizing', 'Travel'],
               ['Face Wash', 'Moisturizer', 'Shampoo', 'Conditioner', 'Lip Balm', 'Sunscreen', 'Body Lotion', 'Hand Cream', 'Face Mask', 'Serum']),
    'BOOKS': ((7, 75), ['Illustrated', 'Complete', 'Pocket', "Collector's", "Beginner's", 'Advanced', 'Practical', 'Essential', 'Classic', 'Modern'],
              ['Cookbook', 'Atlas', 'Novel', 'Field Guide', 'Workbook', 'Dictionary', 'Biography', 'Poetry Collection', 'History', 'Puzzle Book']),
}

# (city, state, ZIP prefix, relative weight). Every state and DC appears, weighted roughly by population.
CITIES = [
    ('New York', 'NY', '100', 60), ('Brooklyn', 'NY', '112', 30), ('Buffalo', 'NY', '142', 8), ('Los Angeles', 'CA', '900', 45),
    ('San Diego', 'CA', '921', 20), ('San Francisco', 'CA', '941', 15), ('San Jose', 'CA', '951', 14), ('Sacramento', 'CA', '958', 12),
    ('Chicago', 'IL', '606', 35), ('Springfield', 'IL', '627', 5), ('Houston', 'TX', '770', 30), ('Dallas', 'TX', '752', 25),
    ('Austin', 'TX', '787', 18), ('San Antonio', 'TX', '782', 17), ('Phoenix', 'AZ', '850', 22), ('Tucson', 'AZ', '857', 8),
    ('Philadelphia', 'PA', '191', 25), ('Pittsburgh', 'PA', '152', 12), ('Miami', 'FL', '331', 20), ('Tampa', 'FL', '336', 14),
    ('Orlando', 'FL', '328', 14), ('Jacksonville', 'FL', '322', 12), ('Columbus', 'OH', '432', 12), ('Cleveland', 'OH', '441', 10),
    ('Cincinnati', 'OH', '452', 9), ('Indianapolis', 'IN', '462', 12), ('Charlotte', 'NC', '282', 13), ('Raleigh', 'NC', '276', 11),
    ('Seattle', 'WA', '981', 18), ('Spokane', 'WA', '992', 5), ('Denver', 'CO', '802', 16), ('Boston', 'MA', '021', 20),
    ('Detroit', 'MI', '482', 14), ('Grand Rapids', 'MI', '495', 6), ('Nashville', 'TN', '372', 11), ('Memphis', 'TN', '381', 8),
    ('Portland', 'OR', '972', 12), ('Las Vegas', 'NV', '891', 12), ('Baltimore', 'MD', '212', 14), ('Milwaukee', 'WI', '532', 8),
    ('Madison', 'WI', '537', 5), ('Albuquerque', 'NM', '871', 7), ('Atlanta', 'GA', '303', 20), ('Kansas City', 'MO', '641', 9),
    ('St. Louis', 'MO', '631', 9), ('Omaha', 'NE', '681', 6), ('Minneapolis', 'MN', '554', 13), ('Newark', 'NJ', '071', 14),
    ('Jersey City', 'NJ', '073', 9), ('New Brunswick', 'NJ', '089', 8), ('Trenton', 'NJ', '086', 4), ('Louisville', 'KY', '402', 8),
    ('New Orleans', 'LA', '701', 8), ('Oklahoma City', 'OK', '731', 8), ('Salt Lake City', 'UT', '841', 8), ('Richmond', 'VA', '232', 8),
    ('Virginia Beach', 'VA', '234', 7), ('Hartford', 'CT', '061', 7), ('Providence', 'RI', '029', 4), ('Birmingham', 'AL', '352', 7),
    ('Little Rock', 'AR', '722', 5), ('Des Moines', 'IA', '503', 5), ('Boise', 'ID', '837', 4), ('Honolulu', 'HI', '968', 4),
    ('Anchorage', 'AK', '995', 2), ('Wichita', 'KS', '672', 5), ('Jackson', 'MS', '392', 4), ('Charleston', 'SC', '294', 5),
    ('Columbia', 'SC', '292', 4), ('Manchester', 'NH', '031', 3), ('Burlington', 'VT', '054', 2), ('Portland', 'ME', '041', 3),
    ('Wilmington', 'DE', '198', 3), ('Washington', 'DC', '200', 5), ('Billings', 'MT', '591', 2), ('Fargo', 'ND', '581', 2),
    ('Sioux Falls', 'SD', '571', 2), ('Cheyenne', 'WY', '820', 1), ('Charleston', 'WV', '253', 3),
]
FIRST_NAMES = ('James Mary Robert Patricia John Jennifer Michael Linda David Elizabeth William Barbara Richard Susan Joseph Jessica '
               'Thomas Sarah Charles Karen Daniel Lisa Matthew Nancy Anthony Betty Mark Sandra Donald Ashley Steven Kimberly Andrew '
               'Emily Paul Donna Joshua Michelle Kenneth Carol Kevin Amanda Brian Melissa George Deborah Timothy Stephanie Ronald '
               'Rebecca Jason Laura Edward Helen Jeffrey Sharon Ryan Cynthia Jacob Kathleen Gary Amy Nicholas Angela Eric Shirley '
               'Jonathan Anna Stephen Brenda Larry Pamela Justin Emma Scott Nicole Brandon Samantha Benjamin Katherine Samuel '
               'Christine Gregory Debra Alexander Rachel Patrick Carolyn Frank Janet Raymond Maria Jack Olivia Dennis Heather Wei '
               'Mei Hiroshi Aiko Raj Priya Carlos Sofia Diego Lucia Omar Fatima Kwame Amara Ivan Elena').split()
LAST_NAMES = ('Smith Johnson Williams Brown Jones Garcia Miller Davis Rodriguez Martinez Hernandez Lopez Gonzalez Wilson Anderson '
              'Thomas Taylor Moore Jackson Martin Lee Perez Thompson White Harris Sanchez Clark Ramirez Lewis Robinson Walker Young '
              'Allen King Wright Scott Torres Nguyen Hill Flores Green Adams Nelson Baker Hall Rivera Campbell Mitchell Carter '
              'Roberts Gomez Phillips Evans Turner Diaz Parker Cruz Edwards Collins Reyes Stewart Morris Morales Murphy Cook Rogers '
              'Gutierrez Ortiz Morgan Cooper Peterson Bailey Reed Kelly Howard Ramos Kim Cox Ward Richardson Watson Brooks Chavez '
              'Wood James Bennett Gray Mendoza Ruiz Hughes Price Alvarez Castillo Sanders Patel Myers Long Ross Foster Chen Wang '
              'Zhang Liu Tanaka Sato Singh Kumar Okafor Mensah Ivanova Novak').split()
STREETS = ('Maple Ave', 'Oak St', 'Pine St', 'Cedar Ln', 'Elm St', 'Washington Blvd', 'Lake Dr', 'Hill Rd', 'Park Ave', 'Main St',
           'River Rd', 'Sunset Blvd', 'Highland Ave', 'Church St', 'Willow Way', 'Spring St', 'Ridge Rd', 'Meadow Ln', 'Forest Dr', 'Union St')
CANCEL_REASONS = ('Customer requested cancellation', 'Payment could not be verified', 'Duplicate order', 'Address could not be verified',
                  'Customer found a better price', 'Item no longer needed')
CARRIERS = (('UPS', 40, '1Z{:016d}'), ('USPS', 30, '9400{:018d}'), ('FEDEX', 25, '{:012d}'), ('DHL', 5, 'JD{:018d}'))
CENT = Decimal('0.01')


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


class Picker:
    """Weighted random choice with a precomputed cumulative table."""
    def __init__(self, items, weights, rng):
        self.items, self.rng = items, rng
        self.cumulative, total = [], 0.0
        for w in weights:
            total += w
            self.cumulative.append(total)
        self.total = total

    def pick(self):
        return self.items[bisect.bisect_left(self.cumulative, self.rng.random() * self.total)]


def daily_counts(start, end, total, rng):
    """Spread `total` orders over the days in [start, end): growth, weekends, and a holiday peak."""
    days = []
    day = start
    while day < end:
        progress = (day - start).days / max(1, (end - start).days)
        weight = 1.0 + 0.45 * progress
        if day.weekday() >= 5:
            weight *= 1.18
        if (day.month == 11 and day.day >= 20) or (day.month == 12 and day.day <= 20):
            weight *= 1.65
        elif day.month == 1:
            weight *= 0.85
        hours = min(24.0, (end - day).total_seconds() / 3600.0)
        weight *= hours / 24.0
        weight *= rng.uniform(0.9, 1.1)
        days.append((day, weight))
        day += timedelta(days=1)
    scale = total / sum(w for _, w in days)
    counts = [(d, int(w * scale)) for d, w in days]
    shortfall = total - sum(c for _, c in counts)
    for i in range(shortfall):
        d, c = counts[-1 - (i % len(counts))]
        counts[-1 - (i % len(counts))] = (d, c + 1)
    return counts


def submitted_time(day, end, rng):
    """A time of day weighted toward the afternoon and evening, never later than `end`.
    On the last, partial day the same shape is squeezed into the hours that have passed."""
    latest = max(1.0, min(86399.0, (end - day).total_seconds() - 1))
    return day + timedelta(seconds=rng.betavariate(2.6, 1.9) * latest)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--database', required=True)
    parser.add_argument('--orders', type=int, default=120000)
    parser.add_argument('--customers', type=int, default=2000)
    parser.add_argument('--months', type=int, default=18)
    parser.add_argument('--seed', type=int, default=437)
    parser.add_argument('--batch-size', type=int, default=2000)
    parser.add_argument('--evidence', help='Also write the summary to this file.')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,19}', args.database):
        raise SystemExit('Database name must start with a letter and use at most 20 letters, digits or underscores.')

    rng = random.Random(args.seed)
    host = os.environ.get('DB_HOST', '127.0.0.1')
    settings = dict(host=host, port=int(os.environ.get('DB_PORT', '3306')), database=args.database,
                    user=os.environ.get('DB_ADMIN_USER', 'root'))
    if host not in ('127.0.0.1', 'localhost', '::1'):
        settings.update(ssl_ca=os.environ['DB_SSL_CA'], ssl_verify_cert=True, ssl_verify_identity=True)
    password = os.environ.get('DB_ADMIN_PASSWORD')
    if password is None:
        password = getpass.getpass('MySQL build account password: ')
    conn = mysql.connector.connect(password=password, autocommit=False, **settings)
    cur = conn.cursor()
    cur.execute("SET time_zone='+00:00'")
    cur.execute("SET NAMES utf8mb4 COLLATE utf8mb4_0900_bin")

    def scalar(sql, params=()):
        cur.execute(sql, params)
        return cur.fetchone()[0]

    if scalar("SELECT COUNT(*) FROM UserAccount WHERE REGEXP_LIKE(LoginName, '^cust[0-9]{5}$')") or scalar('SELECT COUNT(*) FROM OrderHeader') > 2:
        raise SystemExit('This database already has generated data. Build a fresh database to generate again.')
    demo_hash = scalar("SELECT PasswordHash FROM UserAccount WHERE LoginName='customer'")
    staff_id = scalar("SELECT AccountID FROM UserAccount WHERE LoginName='staff'")
    now = scalar('SELECT UTC_TIMESTAMP(6)')
    start = (now - timedelta(days=round(args.months * 30.44))).replace(hour=0, minute=0, second=0, microsecond=0)
    run = str(uuid.uuid4())
    timings = []

    def audit_context(reason):
        cur.execute("SET @audit_actor=NULL, @audit_source='BACKFILL', @audit_context=%s, @audit_reason=%s", (run, reason))

    def insert(table, columns, rows, reason):
        """Insert rows in committed batches, so history captures them and memory stays bounded."""
        began = time.perf_counter()
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (table, ', '.join(columns), ', '.join(['%s'] * len(columns)))
        audit_context(reason)
        for i in range(0, len(rows), args.batch_size):
            cur.executemany(sql, rows[i:i + args.batch_size])
            conn.commit()
        timings.append((table, len(rows), time.perf_counter() - began))

    # Customers, with a home address each; most orders ship to the customer's home.
    first_account = scalar('SELECT MAX(AccountID) FROM UserAccount') + 1
    city_picker = Picker(CITIES, [c[3] for c in CITIES], rng)
    accounts, customers, homes = [], [], {}
    for i in range(args.customers):
        account = first_account + i
        name = '%s %s' % (rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES))
        login = 'cust%05d' % (i + 1)
        accounts.append((account, login, name, login + '@example.invalid', demo_hash, 'CUSTOMER', 1))
        customers.append((account, name))
        city, state, zip3, _ = city_picker.pick()
        homes[account] = (name, '%d %s' % (rng.randrange(10, 9999), rng.choice(STREETS)), city, state,
                          zip3 + '%02d' % rng.randrange(100))
    insert('UserAccount', ['AccountID', 'LoginName', 'DisplayName', 'ContactEmail', 'PasswordHash', 'RoleCode', 'IsActive'],
           accounts, 'Historical backfill: customer accounts')
    insert('Customer', ['CustomerID', 'CustomerName'], customers, 'Historical backfill: customer profiles')
    customer_ids = [a[0] for a in accounts]
    # A few loyal customers order far more often than the rest.
    customer_picker = Picker(customer_ids, [1.0 / (rank + 8) ** 0.9 for rank in range(len(customer_ids))], rng)

    # Products: 30 per category, each with a price, a cost (45 to 75 percent of price) and a popularity.
    first_product = scalar('SELECT MAX(ProductID) FROM Product') + 1
    products, catalogue = [], []
    for category, ((low, high), adjectives, nouns) in CATEGORIES.items():
        names = rng.sample([a + ' ' + n for a in adjectives for n in nouns], 30)
        for name in names:
            product = first_product + len(products)
            price = money(math.exp(rng.uniform(math.log(low), math.log(high))))
            cost = money(price * Decimal(str(rng.uniform(0.45, 0.75))))
            threshold = rng.choice((5, 8, 10, 12, 15, 20, 25))
            active = 0 if rng.random() < 0.03 else 1
            code = '%s-%04d' % (category[:3], product)
            products.append((product, code, name, category, price, cost, active))
            # Moderately skewed popularity (a few best sellers, no single runaway), and cheaper items sell more often.
            catalogue.append({'id': product, 'price': price, 'cost': cost, 'threshold': threshold, 'active': active,
                              'popularity': rng.lognormvariate(0, 0.8) * float(price) ** -0.35})
    insert('Product', ['ProductID', 'ProductCode', 'ProductName', 'CategoryCode', 'CurrentUnitPrice', 'CurrentUnitCost', 'IsActive'],
           products, 'Historical backfill: catalogue')
    sellable = [p for p in catalogue if p['active']]
    product_picker = Picker(sellable, [p['popularity'] for p in sellable], rng)

    # Orders, generated day by day in time order.
    first_order = scalar('SELECT MAX(OrderID) FROM OrderHeader') + 1
    carrier_picker = Picker(CARRIERS, [c[1] for c in CARRIERS], rng)
    headers, lines, shipments, events = [], [], [], []
    span = (now - start).total_seconds()
    for day, count in daily_counts(start, now, args.orders, rng):
        for _ in range(count):
            order = first_order + len(headers)
            customer = customer_picker.pick()
            when = submitted_time(day, now, rng)
            age_hours = (now - when).total_seconds() / 3600.0
            # Prices and costs were about six percent lower at the start of the period.
            drift = Decimal(str(1 - 0.06 * (1 - (when - start).total_seconds() / span)))
            chosen = {}
            for _ in range(rng.choices((1, 2, 3, 4), weights=(55, 28, 12, 5))[0]):
                p = product_picker.pick()
                chosen.setdefault(p['id'], (p, rng.choices((1, 2, 3), weights=(70, 22, 8))[0]))
            # Status depends on age: recent orders are still moving through the workflow.
            roll = rng.random()
            if roll < 0.06 and age_hours > 1:
                status = 'CANCELLED'
            elif age_hours > 96:
                status = 'SHIPPED'
            else:
                ready_chance, ship_chance = min(1.0, age_hours / 20.0), min(1.0, age_hours / 60.0)
                status = 'SHIPPED' if rng.random() < ship_chance else ('READY_TO_SHIP' if rng.random() < ready_chance else 'PENDING')
            dispatched = cancelled = reason = None
            if status == 'SHIPPED':
                dispatched = when + timedelta(hours=rng.uniform(4, 72))
                if dispatched >= now:
                    status, dispatched = 'READY_TO_SHIP', None
            if status == 'CANCELLED':
                cancelled = min(now - timedelta(seconds=1), when + timedelta(hours=rng.uniform(0.5, 36)))
                reason = rng.choice(CANCEL_REASONS)
            name, street, city, state, postal = homes[customer]
            if rng.random() < 0.12:
                c, s, z, _ = city_picker.pick()
                name, street, city, state, postal = (name, '%d %s' % (rng.randrange(10, 9999), rng.choice(STREETS)), c, s,
                                                     z + '%02d' % rng.randrange(100))
            # Shipped orders are inserted as READY_TO_SHIP; inserting the shipment then moves them to
            # SHIPPED through trg_shipment_after_insert, exactly as a live dispatch does.
            headers.append((order, customer, 'backfill-%d' % order, when, 'READY_TO_SHIP' if status == 'SHIPPED' else status,
                            name, street, city, state, postal, 'US', reason, cancelled))
            for number, (p, qty) in enumerate(chosen.values(), start=1):
                lines.append((order, number, p['id'], qty, money(p['price'] * drift), money(p['cost'] * drift)))
                events.append((when, p['id'], -qty))
                if cancelled:
                    events.append((cancelled, p['id'], qty))
            if dispatched:
                carrier, _, pattern = carrier_picker.pick()
                shipments.append((order, carrier, pattern.format(rng.randrange(10 ** 11)), dispatched))

    # Stock: opening stock at the start, then a supplier delivery whenever stock would fall below the
    # reorder point. A few products stop being restocked three weeks before the end, so the low-stock
    # report has real entries.
    events.sort(key=lambda e: e[0])
    by_product = {p['id']: p for p in catalogue}
    demand = {p['id']: 0 for p in catalogue}
    for _, product, qty in events:
        if qty < 0:
            demand[product] -= qty
    months = max(1.0, span / (30.44 * 86400))
    stock, adjustments, deliveries, last_event = {}, [], {}, {}
    starved = set(rng.sample([p['id'] for p in sellable], max(3, len(sellable) // 16)))
    cutoff = now - timedelta(days=21)

    def adjust(product, when, change, reason):
        # Never date a delivery before the product's previous stock event, so the before/after chain stays in time order.
        when = max(when, last_event.get(product, when))
        before = stock.get(product, 0)
        deliveries[product] = deliveries.get(product, 0) + 1
        adjustments.append((product, staff_id, 'backfill-%d-%d' % (product, deliveries[product]), change, before,
                            before + change, reason, when, run))
        stock[product] = before + change

    for p in catalogue:
        monthly = max(4, round(demand[p['id']] / months))
        p['batch'] = max(p['threshold'] * 2, round(monthly * rng.uniform(0.9, 1.4)))
        adjust(p['id'], start - timedelta(hours=1), p['batch'] + p['threshold'], 'Opening stock')
    for when, product, qty in events:
        p = by_product[product]
        if qty < 0:
            need = -qty
            while stock[product] - need < p['threshold'] and not (product in starved and when > cutoff and stock[product] >= need):
                adjust(product, when - timedelta(minutes=rng.randrange(5, 240)), p['batch'], 'Supplier delivery')
        stock[product] += qty
        last_event[product] = when
    insert('StockAdjustment', ['ProductID', 'ActorAccountID', 'AdjustmentReference', 'QuantityChange', 'BeforeQuantity',
                               'AfterQuantity', 'Reason', 'AdjustedAt', 'ContextReference'], adjustments,
           'Historical backfill: opening stock and supplier deliveries')
    insert('Inventory', ['ProductID', 'AvailableQuantity', 'LowStockThreshold'],
           [(p['id'], stock[p['id']], p['threshold']) for p in catalogue], 'Historical backfill: inventory')
    insert('OrderHeader', ['OrderID', 'CustomerID', 'SubmissionReference', 'SubmittedAt', 'StatusCode', 'RecipientName',
                           'StreetAddress', 'City', 'Region', 'PostalCode', 'Country', 'CancellationReason', 'CancelledAt'],
           headers, 'Historical backfill: orders')
    insert('OrderLine', ['OrderID', 'LineNumber', 'ProductID', 'Quantity', 'AcceptedUnitPrice', 'AcceptedUnitCost'],
           lines, 'Historical backfill: order lines')
    insert('Shipment', ['OrderID', 'Carrier', 'TrackingNumber', 'DispatchedAt'], shipments, 'Historical backfill: shipments')
    cur.execute('SET @audit_actor=NULL, @audit_source=NULL, @audit_context=NULL, @audit_reason=NULL')

    began = time.perf_counter()
    for table in ('UserAccount', 'Customer', 'Product', 'Inventory', 'StockAdjustment', 'OrderHeader', 'OrderLine', 'Shipment',
                  'OrderHeaderHistory', 'OrderLineHistory', 'ShipmentHistory', 'InventoryHistory', 'ProductHistory'):
        cur.execute('ANALYZE TABLE ' + table)
        cur.fetchall()
    timings.append(('ANALYZE TABLE statistics', 13, time.perf_counter() - began))

    # Verify the invariants the build checks, at the new volume.
    checks = {
        'orders without lines': 'SELECT COUNT(*) FROM OrderHeader h WHERE NOT EXISTS (SELECT 1 FROM OrderLine l WHERE l.OrderID=h.OrderID)',
        'shipment and status disagree': "SELECT COUNT(*) FROM OrderHeader h LEFT JOIN Shipment s ON s.OrderID=h.OrderID "
                                        "WHERE (h.StatusCode='SHIPPED')<>(s.OrderID IS NOT NULL)",
        'stock not reconciled': "SELECT COUNT(*) FROM Inventory i WHERE i.AvailableQuantity <> "
                                "COALESCE((SELECT SUM(a.QuantityChange) FROM StockAdjustment a WHERE a.ProductID=i.ProductID),0) - "
                                "COALESCE((SELECT SUM(l.Quantity) FROM OrderLine l JOIN OrderHeader h ON h.OrderID=l.OrderID "
                                "WHERE l.ProductID=i.ProductID AND h.StatusCode<>'CANCELLED'),0)",
        'orders without an open history version': 'SELECT COUNT(*) FROM OrderHeader h WHERE NOT EXISTS (SELECT 1 FROM OrderHeaderHistory v '
                                                  'WHERE v.OrderID=h.OrderID AND v.ValidTo IS NULL AND v.StatusCode=h.StatusCode)',
    }
    problems = {label: scalar(sql) for label, sql in checks.items()}
    counts = {t: scalar('SELECT COUNT(*) FROM ' + t) for t in (
        'UserAccount', 'Customer', 'Product', 'StockAdjustment', 'OrderHeader', 'OrderLine', 'Shipment', 'OrderHeaderHistory',
        'OrderLineHistory', 'ShipmentHistory', 'InventoryHistory', 'ProductHistory')}
    cur.execute('SELECT StatusCode, COUNT(*) FROM OrderHeader GROUP BY StatusCode')
    statuses = dict(cur.fetchall())
    low_stock = scalar('SELECT COUNT(*) FROM v_low_stock')
    conn.close()

    report = ['Data generation for database %s' % args.database,
              'Run %s at %s UTC, seed %d' % (run, now.strftime('%Y-%m-%d %H:%M:%S'), args.seed),
              'Business dates from %s to %s' % (start.strftime('%Y-%m-%d'), now.strftime('%Y-%m-%d %H:%M')), '',
              'Rows loaded (each also written to its history table by the capture triggers):']
    total_rows, total_time = 0, 0.0
    for table, rows, seconds in timings:
        report.append('  %-26s %9d rows %8.1f s %10.0f rows/s' % (table, rows, seconds, rows / seconds if seconds else 0))
        if table != 'ANALYZE TABLE statistics':
            total_rows, total_time = total_rows + rows, total_time + seconds
    report.append('  %-26s %9d rows %8.1f s' % ('total', total_rows, total_time))
    report += ['', 'Table sizes after the load:'] + ['  %-22s %10d' % item for item in counts.items()]
    report += ['', 'Orders by status: ' + ', '.join('%s %d' % item for item in sorted(statuses.items())),
               'Products at or below their low-stock threshold: %d' % low_stock, '', 'Invariant checks (all must be 0):']
    report += ['  %-40s %d' % item for item in problems.items()]
    text = '\n'.join(report) + '\n'
    print(text)
    if args.evidence:
        with open(args.evidence, 'w') as handle:
            handle.write(text)
    if any(problems.values()):
        raise SystemExit('Generated data failed an invariant check.')


if __name__ == '__main__':
    main()
