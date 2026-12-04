"""Server-side paged grids.

Each grid is a whitelist: the columns it may return, the filters it accepts, and the sort key that
pages it. The browser proposes filters by name; the server builds the WHERE clause from the
whitelist only, binds every value as a parameter, and returns one page at a time.

Scrolling grids use keyset paging: the browser sends back the sort key of the last row it has, and
the next page starts right after it, so page 1 and page 2,000 cost the same. Row counts are a
separate request, cached briefly per filter. The audit grid is a search screen that users narrow to
one record, so it uses numbered pages (OFFSET) with a depth cap, as the grid lecture recommends for
shallow, page-numbered admin views.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import threading
import time


class GridError(ValueError):
    pass


class Column:
    def __init__(self, key, label, sql, kind='text', link=None, staff_only=False, customer_hidden=False):
        self.key, self.label, self.sql, self.kind, self.link, self.staff_only = key, label, sql, kind, link, staff_only
        self.customer_hidden = customer_hidden  # returned to customers for the page's use, but not shown as a column


class Filter:
    """kind: select (equals one lookup code), text_prefix, int, date_from, date_to, flag (1 means apply sql)."""
    def __init__(self, key, label, sql, kind, lookup=None, staff_only=False):
        self.key, self.label, self.sql, self.kind, self.lookup, self.staff_only = key, label, sql, kind, lookup, staff_only


class Grid:
    def __init__(self, key, title, source, columns, sort, filters, screens, scope=None, paging='keyset', page_size=50, flag_sorts=None):
        self.key, self.title, self.source, self.columns, self.sort = key, title, source, columns, sort
        self.filters = {f.key: f for f in filters}
        self.screens, self.scope, self.paging, self.page_size = screens, scope, paging, page_size
        self.flag_sorts = flag_sorts or {}  # a flag filter that brings its own order, such as the low-stock list

    def sort_for(self, args):
        for key, sort in self.flag_sorts.items():
            if args.get(key) == '1':
                return sort
        return self.sort

    def definition(self, user):
        staff = not user.is_customer
        return {
            'key': self.key, 'title': self.title, 'paging': self.paging, 'page_size': self.page_size,
            'columns': [{'key': c.key, 'label': c.label, 'kind': 'hidden' if c.customer_hidden and not staff else c.kind, 'link': c.link}
                        for c in self.columns if staff or not c.staff_only],
            'filters': [{'key': f.key, 'label': f.label, 'kind': f.kind, 'lookup': f.lookup}
                        for f in self.filters.values() if staff or not f.staff_only],
        }

    # Query building --------------------------------------------------------------------------------

    def _where(self, user, args):
        clauses, params = [], []
        if self.scope:
            clause, values = self.scope(user)
            if clause:
                clauses.append(clause)
                params += values
        for key, raw in args.items():
            if key in ('after', 'page', 'limit') or raw in (None, ''):
                continue
            f = self.filters.get(key)
            if f is None or (f.staff_only and user.is_customer):
                raise GridError('Unknown filter: ' + key)
            value = str(raw).strip()
            if len(value) > 100:
                raise GridError('Filter value is too long: ' + key)
            if f.kind == 'select':
                clauses.append(f.sql if '%s' in f.sql else f.sql + ' = %s')
                params.append(value)
            elif f.kind == 'text_prefix':
                # A prefix search can use an index; % and _ in the input are matched literally.
                escaped = value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
                clauses.append(f.sql + " LIKE %s")
                params.append(escaped + '%')
            elif f.kind == 'int':
                if not _whole(value):
                    raise GridError(f.label + ' must be a number.')
                clauses.append(f.sql + ' = %s')
                params.append(int(value))
            elif f.kind in ('date_from', 'date_to'):
                try:
                    day = date.fromisoformat(value)
                except ValueError:
                    raise GridError(f.label + ' must be a date (YYYY-MM-DD).') from None
                # Whole days, without wrapping the indexed column in a function.
                if f.kind == 'date_from':
                    clauses.append(f.sql + ' >= %s')
                    params.append(datetime.combine(day, datetime.min.time()))
                else:
                    clauses.append(f.sql + ' < %s')
                    params.append(datetime.combine(day + timedelta(days=1), datetime.min.time()))
            elif f.kind == 'flag':
                if value == '1':
                    clauses.append(f.sql)
            elif f.kind == 'record':
                # Numeric record keys (orders, products, accounts) and code keys (indicators, roles,
                # forms, workflows) live in separately typed columns, so each filter can use an index.
                if _whole(value):
                    clauses.append('a.RootID = %s')
                    params.append(int(value))
                else:
                    clauses.append('a.RootCode = %s')
                    params.append(value)
            else:
                raise GridError('Unsupported filter kind.')
        return clauses, params

    def _select(self, user):
        staff = not user.is_customer
        return ', '.join('%s AS `%s`' % (c.sql, c.key) for c in self.columns if staff or not c.staff_only)

    def page_sql(self, user, args):
        """The statement and parameters of one page, as page() runs it (the Control page shows its plan)."""
        limit = _bounded(args.get('limit'), self.page_size, 200, 'Page size')
        clauses, params = self._where(user, args)
        sort = self.sort_for(args)
        order = ', '.join('%s %s' % (sql, direction) for sql, direction, _ in sort)
        if self.paging == 'keyset':
            after = args.get('after')
            if after:
                cursor = self._parse_cursor(after, sort)
                clause, values = self._keyset_clause(cursor, sort)
                clauses.append(clause)
                params += values
            where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
            # Ask for one extra row: if it exists, there is another page. No count needed to know that.
            return 'SELECT %s FROM %s%s ORDER BY %s LIMIT %d' % (self._select(user), self.source, where, order, limit + 1), params, limit
        page = _bounded(args.get('page'), 1, 200, 'Page number')
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        return ('SELECT %s FROM %s%s ORDER BY %s LIMIT %d OFFSET %d' % (
            self._select(user), self.source, where, order, limit + 1, (page - 1) * limit), params, limit)

    def page(self, db, user, args):
        sql, params, limit = self.page_sql(user, args)
        started = time.perf_counter()
        rows = db.query(sql, params)
        elapsed = time.perf_counter() - started
        has_more = len(rows) > limit
        rows = rows[:limit]
        if self.paging == 'keyset':
            next_cursor = None
            if has_more and rows:
                next_cursor = json.dumps([_jsonable(rows[-1][key]) for _, _, key in self.sort_for(args)])
            return {'rows': [_row(r) for r in rows], 'next': next_cursor, 'has_more': has_more,
                    'elapsed_ms': round(elapsed * 1000, 1)}
        return {'rows': [_row(r) for r in rows], 'page': _bounded(args.get('page'), 1, 200, 'Page number'), 'has_more': has_more,
                'elapsed_ms': round(elapsed * 1000, 1)}

    def count(self, db, user, args, cap=None):
        clauses, params = self._where(user, args)
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        if cap:
            sql = 'SELECT COUNT(*) AS n FROM (SELECT 1 FROM %s%s LIMIT %d) capped' % (self.source, where, cap + 1)
        else:
            sql = 'SELECT COUNT(*) AS n FROM %s%s' % (self.source, where)
        n = db.query_one(sql, params)['n']
        return {'count': min(n, cap) if cap else n, 'capped': bool(cap and n > cap)}

    def _parse_cursor(self, text, sort):
        try:
            values = json.loads(text)
        except ValueError:
            raise GridError('Invalid page cursor.') from None
        if not isinstance(values, list) or len(values) != len(sort):
            raise GridError('Invalid page cursor.')
        parsed = []
        for value, (_, _, key) in zip(values, sort):
            column = next(c for c in self.columns if c.key == key)
            try:
                parsed.append(datetime.fromisoformat(value) if column.kind == 'datetime'
                              else int(value) if column.kind in ('int', 'link') else str(value))
            except (TypeError, ValueError):
                raise GridError('Invalid page cursor.') from None
        return parsed

    def _keyset_clause(self, cursor, sort):
        """(a, b) after (x, y) written out as a < x OR (a = x AND b < y), which MySQL turns into an index range."""
        parts, params = [], []
        for i, (sql, direction, _) in enumerate(sort):
            equal = ['%s = %%s' % s for s, _, _ in sort[:i]]
            parts.append('(' + ' AND '.join(equal + ['%s %s %%s' % (sql, '<' if direction == 'DESC' else '>')]) + ')')
            params += cursor[:i] + [cursor[i]]
        return '(' + ' OR '.join(parts) + ')', params


def _jsonable(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def _row(row):
    return {k: _jsonable(v) for k, v in row.items()}


def _whole(text):
    """Plain digits only: isdigit() alone also accepts characters such as '²', which int() then refuses."""
    return text.isascii() and text.isdigit()


def _bounded(text, default, highest, label):
    """A page size or page number from the request, kept between 1 and highest."""
    if not text:
        return default
    if not _whole(text):
        raise GridError(label + ' must be a whole number.')
    return min(max(int(text), 1), highest)


class CountCache:
    """Counts are slower than pages and change slowly, so each filter's count is kept for 30 seconds."""
    def __init__(self, ttl=30):
        self.ttl, self.items, self.lock = ttl, {}, threading.Lock()

    def get(self, key, compute):
        now = time.monotonic()
        with self.lock:
            hit = self.items.get(key)
            if hit and now - hit[0] < self.ttl:
                return hit[1] | {'cached': True}
        value = compute()
        with self.lock:
            if len(self.items) > 500:
                self.items.clear()
            self.items[key] = (now, value)
        return value | {'cached': False}


ORDER_VALUE = '(SELECT SUM(l.Quantity*l.AcceptedUnitPrice) FROM OrderLine l WHERE l.OrderID=h.OrderID)'
ORDER_UNITS = '(SELECT SUM(l.Quantity) FROM OrderLine l WHERE l.OrderID=h.OrderID)'

GRIDS = {
    'orders': Grid(
        'orders', 'Orders',
        'OrderHeader h JOIN Customer c ON c.CustomerID=h.CustomerID JOIN OrderStatus s ON s.StatusCode=h.StatusCode '
        'LEFT JOIN Shipment sh ON sh.OrderID=h.OrderID',
        [Column('order_id', 'Order', 'h.OrderID', 'link', link='/orders/{}'),
         Column('submitted_at', 'Submitted (UTC)', 'h.SubmittedAt', 'datetime'),
         Column('customer', 'Customer', 'c.CustomerName', staff_only=True),
         Column('status', 'Status', 'h.StatusCode', 'status'),
         Column('status_name', 'Status name', 's.StatusName', 'hidden'),
         Column('region', 'State', 'h.Region'),
         Column('units', 'Units', ORDER_UNITS, 'int'),
         Column('value', 'Value', ORDER_VALUE, 'money'),
         Column('carrier', 'Carrier', 'sh.Carrier', 'lookup:CARRIER'),
         Column('dispatched_at', 'Dispatched (UTC)', 'sh.DispatchedAt', 'datetime')],
        [('h.SubmittedAt', 'DESC', 'submitted_at'), ('h.OrderID', 'DESC', 'order_id')],
        [Filter('status', 'Status', 'h.StatusCode', 'select', 'ORDER_STATUS'),
         Filter('submitted_from', 'Submitted from', 'h.SubmittedAt', 'date_from'),
         Filter('submitted_to', 'Submitted to', 'h.SubmittedAt', 'date_to'),
         Filter('dispatched_from', 'Dispatched from', 'sh.DispatchedAt', 'date_from', staff_only=True),
         Filter('dispatched_to', 'Dispatched to', 'sh.DispatchedAt', 'date_to', staff_only=True),
         Filter('cancelled_from', 'Cancelled from', 'h.CancelledAt', 'date_from', staff_only=True),
         Filter('cancelled_to', 'Cancelled to', 'h.CancelledAt', 'date_to', staff_only=True),
         Filter('region', 'State', 'h.Region', 'select', 'REGION_US'),
         # NO_SEMIJOIN keeps the EXISTS as a check per order, so MySQL walks ix_order_time newest first and stops
         # when the page is full (2.3 ms). As a semijoin it collected and sorted every matching order first (177 ms).
         Filter('category', 'Category', 'EXISTS (SELECT /*+ NO_SEMIJOIN() */ 1 FROM OrderLine cl JOIN Product cp '
                'ON cp.ProductID=cl.ProductID WHERE cl.OrderID=h.OrderID AND cp.CategoryCode=%s)', 'select', 'PRODUCT_CATEGORY'),
         Filter('carrier', 'Carrier', 'sh.Carrier', 'select', 'CARRIER', staff_only=True),
         Filter('customer', 'Customer name starts with', 'c.CustomerName', 'text_prefix', staff_only=True),
         Filter('order_id', 'Order number', 'h.OrderID', 'int')],
        ('ORDERS', 'MY_ORDERS'),
        # Customers only ever see their own orders; the scope is added on the server, never sent by the browser.
        scope=lambda user: ('h.CustomerID = %s', [user.account_id]) if user.is_customer else (None, [])),
    'products': Grid(
        'products', 'Products',
        'Product p JOIN Inventory i ON i.ProductID=p.ProductID',
        [Column('product_id', 'ID', 'p.ProductID', 'int', customer_hidden=True),  # the shop's cart needs it
         Column('code', 'Code', 'p.ProductCode'),
         Column('name', 'Product', 'p.ProductName'),
         Column('category', 'Category', 'p.CategoryCode', 'lookup:PRODUCT_CATEGORY'),
         Column('price', 'Price', 'p.CurrentUnitPrice', 'money'),
         Column('cost', 'Cost', 'p.CurrentUnitCost', 'money', staff_only=True),
         Column('available', 'Available', 'i.AvailableQuantity', 'int'),
         Column('threshold', 'Low-stock threshold', 'i.LowStockThreshold', 'int', staff_only=True),
         Column('low_stock', 'Low stock', '(p.IsActive=1 AND i.AvailableQuantity<=i.LowStockThreshold)', 'flag', staff_only=True),
         Column('active', 'Active', 'p.IsActive', 'flag', staff_only=True)],  # customers only see active products
        [('p.ProductCode', 'ASC', 'code')],
        [Filter('category', 'Category', 'p.CategoryCode', 'select', 'PRODUCT_CATEGORY'),
         Filter('name', 'Name starts with', 'p.ProductName', 'text_prefix'),
         Filter('code', 'Code starts with', 'p.ProductCode', 'text_prefix'),
         Filter('low_stock', 'Low stock only', 'p.IsActive=1 AND i.AvailableQuantity<=i.LowStockThreshold', 'flag', staff_only=True),
         Filter('inactive', 'Inactive only', 'p.IsActive=0', 'flag', staff_only=True)],
        ('PRODUCTS', 'LOW_STOCK', 'CATALOG'),
        scope=lambda user: ('p.IsActive = 1', []) if user.is_customer else (None, []),
        # RQ-02: the low-stock list shows the fewest units first, then by code. It is short, so no index is needed.
        flag_sorts={'low_stock': [('i.AvailableQuantity', 'ASC', 'available'), ('p.ProductCode', 'ASC', 'code')]}),
    'accounts': Grid(
        'accounts', 'Accounts',
        'UserAccount u JOIN Role r ON r.RoleCode=u.RoleCode LEFT JOIN Customer c ON c.CustomerID=u.AccountID',
        [Column('account_id', 'ID', 'u.AccountID', 'int'),
         Column('login', 'Login', 'u.LoginName'),
         Column('name', 'Display name', 'u.DisplayName'),
         Column('email', 'Contact e-mail', 'u.ContactEmail'),
         Column('role', 'Role', 'u.RoleCode', 'lookup:ROLE'),
         Column('customer_name', 'Customer name', 'c.CustomerName'),
         Column('active', 'Active', 'u.IsActive', 'flag')],
        [('u.AccountID', 'ASC', 'account_id')],
        [Filter('role', 'Role', 'u.RoleCode', 'select', 'ROLE'),
         Filter('login', 'Login starts with', 'u.LoginName', 'text_prefix'),
         Filter('inactive', 'Inactive only', 'u.IsActive=0', 'flag')],
        ('ACCOUNTS',)),
    'rejected': Grid(
        'rejected', 'Rejected operations',
        "RejectedOperation x LEFT JOIN UserAccount u ON u.AccountID=x.AccountID "
        "LEFT JOIN ErrorCatalog e ON e.ErrorCode=x.ErrorCode "
        "LEFT JOIN ErrorCatalog ep ON ep.ErrorCode=SUBSTRING_INDEX(x.ErrorCode, ':', 1)",
        [Column('rejection_id', 'ID', 'x.RejectionID', 'int'),
         Column('occurred_at', 'When (UTC)', 'x.OccurredAt', 'datetime'),
         Column('operation', 'Operation', 'x.OperationName'),
         Column('login', 'Person', "COALESCE(u.LoginName, '(unknown)')"),
         Column('system', 'Acting system', 'x.ActingSystem'),
         Column('error_class', 'Class', "COALESCE(e.ErrorClass, ep.ErrorClass, 'CRITICAL')", 'error_class'),
         Column('error_code', 'Code', 'x.ErrorCode'),
         Column('target', 'Target', 'x.TargetKey'),
         Column('context', 'Reference', 'x.ContextReference')],
        [('x.OccurredAt', 'DESC', 'occurred_at'), ('x.RejectionID', 'DESC', 'rejection_id')],
        [Filter('operation', 'Operation starts with', 'x.OperationName', 'text_prefix'),
         Filter('error_code', 'Code starts with', 'x.ErrorCode', 'text_prefix'),
         Filter('from', 'From', 'x.OccurredAt', 'date_from'),
         Filter('to', 'To', 'x.OccurredAt', 'date_to')],
        ('REJECTED_OPERATIONS',)),
    'audit': Grid(
        'audit', 'Audit trail',
        'v_audit_grid a LEFT JOIN UserAccount u ON u.AccountID=a.ChangedByAccountID',
        [Column('event_time', 'When (UTC)', 'a.EventTime', 'datetime'),
         Column('table_name', 'Table', 'a.TableName'),
         Column('record', 'Record', 'a.RecordKey'),
         Column('root_entity', 'Entity', 'a.RootEntity', 'hidden'),
         Column('root_id', 'Entity ID', 'COALESCE(CAST(a.RootID AS CHAR), a.RootCode)', 'hidden'),
         Column('attribute', 'Attribute', 'a.Attribute'),
         Column('old_value', 'Old value', 'a.OldValue', 'value'),
         Column('new_value', 'New value', 'a.NewValue', 'value'),
         Column('changed_by', 'Changed by', "COALESCE(u.LoginName, '(system)')"),
         Column('system', 'Acting system', 'a.ActingSystem'),
         Column('source', 'Source', 'a.ChangeSource', 'lookup:CHANGE_SOURCE'),
         Column('reason', 'Reason', 'a.ChangeReason'),
         Column('correlation', 'Correlation', 'a.CorrelationID', 'hidden'),
         Column('history_id', 'Version', 'a.HistoryID', 'int')],
        [('a.EventTime', 'DESC', 'event_time'), ('a.TableName', 'ASC', 'table_name'),
         ('a.HistoryID', 'DESC', 'history_id'), ('a.Attribute', 'ASC', 'attribute')],
        [Filter('entity', 'Entity', 'a.RootEntity', 'select', 'AUDIT_ENTITY'),
         Filter('record_id', 'Record ID', 'a.RootID', 'record'),
         Filter('table', 'Table', 'a.TableName', 'select', 'AUDITED_TABLE'),
         Filter('attribute', 'Attribute', 'a.Attribute', 'select'),
         Filter('changed_by', 'Changed by (login)', 'a.ChangedByAccountID = (SELECT AccountID FROM UserAccount WHERE LoginName=%s)', 'select'),
         Filter('source', 'Source', 'a.ChangeSource', 'select', 'CHANGE_SOURCE'),
         Filter('from', 'From', 'a.EventTime', 'date_from'),
         Filter('to', 'To', 'a.EventTime', 'date_to')],
        ('AUDIT_TRAIL',), paging='offset'),
}
