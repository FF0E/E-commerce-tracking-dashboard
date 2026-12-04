"""JSON endpoints used by the browser. Reads are parameterized SELECTs; writes call public procedures."""
from datetime import date, datetime, time as day_start, timedelta
from decimal import Decimal
import json
import re

from flask import Blueprint, current_app, g, jsonify, request, session

from .auth import current_user, record_denial, requires, signed_in
from .db import DatabaseError
from .grids import GRIDS, GridError

bp = Blueprint('api', __name__, url_prefix='/api')
NAME = re.compile(r'^[A-Z][A-Z0-9_]{0,39}$')

# Statements the Control page also explains, kept here so its plans are of the queries these endpoints run.
PLACED_SQL = ('SELECT COUNT(DISTINCT h.OrderID) AS orders, COALESCE(SUM(l.Quantity*l.AcceptedUnitPrice),0) AS value, '
              'COALESCE(SUM(l.Quantity),0) AS units FROM OrderHeader h JOIN OrderLine l ON l.OrderID=h.OrderID '
              'WHERE h.SubmittedAt >= %s AND h.SubmittedAt < %s')
MONTHLY_SALES_SQL = (
    # LEFT(datetime, 7) is the YYYY-MM month; it avoids a format string with % signs next to bound parameters.
    "SELECT LEFT(sh.DispatchedAt, 7) AS month, COUNT(DISTINCT sh.OrderID) AS orders, "
    'SUM(l.Quantity*l.AcceptedUnitPrice) AS sales, SUM(l.Quantity*(l.AcceptedUnitPrice-l.AcceptedUnitCost)) AS profit '
    "FROM Shipment sh JOIN OrderHeader h ON h.OrderID=sh.OrderID AND h.StatusCode='SHIPPED' JOIN OrderLine l ON l.OrderID=sh.OrderID "
    'WHERE sh.DispatchedAt >= %s AND sh.DispatchedAt < %s GROUP BY month ORDER BY month')
AUDIT_RECORD_SQL = ("SELECT a.EventTime, a.HistoryID, a.TableName, a.RecordKey, a.Attribute, a.OldValue, a.NewValue, a.ChangeType, "
                    "COALESCE(u.LoginName, '(system)') AS ChangedBy, a.ActingSystem, a.ChangeSource, a.CorrelationID, a.ChangeReason "
                    "FROM v_audit_grid a LEFT JOIN UserAccount u ON u.AccountID=a.ChangedByAccountID "
                    "WHERE a.RootEntity=%s AND {key} ORDER BY a.EventTime, a.TableName, a.HistoryID, a.Attribute")


def db():
    return current_app.extensions['db']


def meta():
    return current_app.extensions['meta']


def plain(value):
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, datetime):
        # Full precision: history is stamped to the microsecond, and as-of queries depend on it.
        return value.isoformat(sep=' ')
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def ok(**data):
    return jsonify({'outcome': 'ok', **plain(data)})


def invalid(fields, message=None):
    info = meta().error('invalid')
    return jsonify({'outcome': 'error', **info, 'message': message or info['message'], 'fields': fields, 'reference': g.context}), 400


def body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def write(procedure, *args):
    """Call a public procedure with the session token and this request's reference."""
    rows = db().call(procedure, session['token'], g.context, *args)
    result = rows[0] if rows else {}
    payload = {'result': result, 'reference': g.context}
    if result.get('WarningCode'):
        payload['warning'] = meta().error(result['WarningCode'])
    return payload


def parse_day(text):
    try:
        return date.fromisoformat(text) if text else db().query_one('SELECT UTC_DATE() AS d')['d']
    except ValueError:
        return None


# --- Who am I, lookups, forms ---------------------------------------------------------------------

@bp.get('/me')
@signed_in
def me():
    user = current_user()
    return ok(account_id=user.account_id, login=user.login, name=user.name, role=user.role, role_name=user.role_name,
              is_customer=user.is_customer, entitlements=sorted('%s:%s' % e for e in user.entitlements))


@bp.get('/indicators/<name>')
@signed_in
def indicators(name):
    """The one generic endpoint that fills every combo box, from v_lookup."""
    if not NAME.match(name):
        return invalid({'name': 'Unknown list.'})
    return ok(name=name, values=meta().lookup(name, include_inactive=request.args.get('all') == '1'))


@bp.get('/forms/<code>')
@signed_in
def form(code):
    if not NAME.match(code):
        return invalid({'code': 'Unknown form.'})
    return ok(code=code, fields=meta().form(code))


# --- Grids ----------------------------------------------------------------------------------------

def grid_for(key):
    grid = GRIDS.get(key)
    user = current_user()
    if grid is None or not any(user.can('SCREEN', s) for s in grid.screens):
        record_denial('grid:' + key, None, 'forbidden')
        return None
    return grid


@bp.get('/grids/<key>')
@signed_in
def grid_definition(key):
    grid = grid_for(key)
    if grid is None:
        return jsonify(meta().error('forbidden') | {'outcome': 'error'}), 403
    return ok(grid=grid.definition(current_user()))


@bp.get('/grids/<key>/rows')
@signed_in
def grid_rows(key):
    grid = grid_for(key)
    if grid is None:
        return jsonify(meta().error('forbidden') | {'outcome': 'error'}), 403
    try:
        return ok(**grid.page(db(), current_user(), request.args.to_dict()))
    except GridError as exc:
        return invalid({'filters': str(exc)}, str(exc))


@bp.get('/grids/<key>/count')
@signed_in
def grid_count(key):
    grid = grid_for(key)
    if grid is None:
        return jsonify(meta().error('forbidden') | {'outcome': 'error'}), 403
    user = current_user()
    args = {k: v for k, v in request.args.to_dict().items() if k not in ('after', 'page', 'limit')}
    cache_key = (key, user.account_id if user.is_customer else 'staff', tuple(sorted(args.items())))
    try:
        cap = 10000 if grid.paging == 'offset' else None
        return ok(**current_app.extensions['counts'].get(cache_key, lambda: grid.count(db(), user, args, cap)))
    except GridError as exc:
        return invalid({'filters': str(exc)}, str(exc))


# --- Dashboard ------------------------------------------------------------------------------------

@bp.get('/dashboard')
@requires('SCREEN', 'DASHBOARD')
def dashboard():
    day = parse_day(request.args.get('date'))
    if day is None:
        return invalid({'date': 'Use a date in the form YYYY-MM-DD.'})
    start = datetime.combine(day, day_start.min)
    end = start + timedelta(days=1)
    week_ago = start - timedelta(days=7)
    q, q1 = db().query, db().query_one

    def placed(a, b):
        return q1(PLACED_SQL, (a, b))

    def shipped(a, b):
        return q1('SELECT COUNT(DISTINCT sh.OrderID) AS orders, COALESCE(SUM(l.Quantity*l.AcceptedUnitPrice),0) AS value, '
                  'COALESCE(SUM(l.Quantity*(l.AcceptedUnitPrice-l.AcceptedUnitCost)),0) AS profit '
                  'FROM Shipment sh JOIN OrderLine l ON l.OrderID=sh.OrderID WHERE sh.DispatchedAt >= %s AND sh.DispatchedAt < %s', (a, b))

    def cancelled(a, b):
        return q1("SELECT COUNT(*) AS orders FROM OrderHeader WHERE StatusCode='CANCELLED' AND CancelledAt >= %s AND CancelledAt < %s", (a, b))

    today, last_week = placed(start, end), placed(week_ago, week_ago + timedelta(days=1))
    ship_today, ship_last_week = shipped(start, end), shipped(week_ago, week_ago + timedelta(days=1))
    cancel_today, cancel_last_week = cancelled(start, end), cancelled(week_ago, week_ago + timedelta(days=1))
    # "Open" statuses are the ones the workflow can still move on from, read from WorkflowTransition.
    open_orders = q("SELECT s.StatusCode AS status, s.StatusName AS name, COUNT(h.OrderID) AS orders FROM OrderStatus s "
                    "LEFT JOIN OrderHeader h ON h.StatusCode=s.StatusCode WHERE s.StatusCode IN (SELECT FromStatus FROM WorkflowTransition "
                    "WHERE WorkflowName='ORDER' AND IsActive=1 AND FromStatus<>ToStatus) GROUP BY s.StatusCode, s.StatusName, s.DisplayOrder "
                    "ORDER BY s.DisplayOrder")
    low_stock = q1('SELECT COUNT(*) AS products FROM v_low_stock')['products']
    by_status = q('SELECT h.StatusCode AS status, s.StatusName AS name, COUNT(*) AS orders FROM OrderHeader h '
                  'JOIN OrderStatus s ON s.StatusCode=h.StatusCode WHERE h.SubmittedAt >= %s AND h.SubmittedAt < %s '
                  'GROUP BY h.StatusCode, s.StatusName, s.DisplayOrder ORDER BY s.DisplayOrder', (start, end))
    trend_rows = q('SELECT DATE(h.SubmittedAt) AS day, COUNT(DISTINCT h.OrderID) AS orders, SUM(l.Quantity*l.AcceptedUnitPrice) AS value '
                   'FROM OrderHeader h JOIN OrderLine l ON l.OrderID=h.OrderID WHERE h.SubmittedAt >= %s AND h.SubmittedAt < %s '
                   'GROUP BY DATE(h.SubmittedAt)', (start - timedelta(days=29), end))
    by_day = {r['day']: r for r in trend_rows}
    trend = []
    for i in range(29, -1, -1):
        d = day - timedelta(days=i)
        r = by_day.get(d)
        trend.append({'day': d, 'orders': r['orders'] if r else 0, 'value': r['value'] if r else Decimal('0')})
    # Reports decode codes through the lookup tables with a LEFT JOIN, so an unknown code still shows.
    categories = q("SELECT p.CategoryCode AS code, COALESCE(v.Description, CONCAT(p.CategoryCode, ' (unknown code)')) AS name, "
                   "SUM(l.Quantity*l.AcceptedUnitPrice) AS value, SUM(l.Quantity) AS units FROM OrderHeader h "
                   "JOIN OrderLine l ON l.OrderID=h.OrderID JOIN Product p ON p.ProductID=l.ProductID "
                   "LEFT JOIN IndicatorValue v ON v.IndicatorName='PRODUCT_CATEGORY' AND v.IndicatorValue=p.CategoryCode "
                   "WHERE h.SubmittedAt >= %s AND h.SubmittedAt < %s GROUP BY p.CategoryCode, v.Description ORDER BY value DESC", (start, end))
    regions = q("SELECT h.Region AS code, COALESCE(v.Description, h.Region) AS name, COUNT(DISTINCT h.OrderID) AS orders, "
                "SUM(l.Quantity*l.AcceptedUnitPrice) AS value FROM OrderHeader h JOIN OrderLine l ON l.OrderID=h.OrderID "
                "LEFT JOIN IndicatorValue v ON v.IndicatorName=CONCAT('REGION_', h.Country) AND v.IndicatorValue=h.Region "
                "WHERE h.SubmittedAt >= %s AND h.SubmittedAt < %s GROUP BY h.Region, v.Description ORDER BY value DESC LIMIT 10", (start, end))
    as_of = q1('SELECT UTC_TIMESTAMP() AS t')['t']
    return ok(day=day, as_of=as_of, compare_day=week_ago.date(),
              placed=today, placed_last_week=last_week, shipped=ship_today, shipped_last_week=ship_last_week,
              cancelled=cancel_today, cancelled_last_week=cancel_last_week, open_orders=open_orders, low_stock=low_stock,
              by_status=by_status, trend=trend, categories=categories, regions=regions)


# --- Orders ---------------------------------------------------------------------------------------

@bp.get('/orders/<int:order_id>')
@requires('SCREEN', 'ORDER_DETAIL')
def order_detail(order_id):
    user = current_user()
    sql = ('SELECT h.OrderID, h.CustomerID, c.CustomerName, h.SubmissionReference, h.SubmittedAt, h.StatusCode, s.StatusName, '
           'h.RecipientName, h.StreetAddress, h.City, h.Region, h.PostalCode, h.Country, h.CancellationReason, h.CancelledAt '
           'FROM OrderHeader h JOIN Customer c ON c.CustomerID=h.CustomerID JOIN OrderStatus s ON s.StatusCode=h.StatusCode '
           'WHERE h.OrderID=%s')
    params = [order_id]
    if user.is_customer:
        sql += ' AND h.CustomerID=%s'
        params.append(user.account_id)
    header = db().query_one(sql, params)
    if header is None:
        # Another customer's order looks exactly like a missing one.
        record_denial('order_detail', str(order_id), 'not_found:order')
        return jsonify(meta().error('not_found:order') | {'outcome': 'error'}), 404
    lines = db().query('SELECT l.LineNumber, l.ProductID, p.ProductCode, p.ProductName, l.Quantity, l.AcceptedUnitPrice, '
                       'l.AcceptedUnitCost, l.Quantity*l.AcceptedUnitPrice AS LineValue FROM OrderLine l '
                       'JOIN Product p ON p.ProductID=l.ProductID WHERE l.OrderID=%s ORDER BY l.LineNumber', (order_id,))
    if user.is_customer:
        for line in lines:
            line.pop('AcceptedUnitCost')
    shipment = db().query_one('SELECT s.Carrier, COALESCE(v.Description, s.Carrier) AS CarrierName, s.TrackingNumber, s.DispatchedAt '
                              "FROM Shipment s LEFT JOIN IndicatorValue v ON v.IndicatorName='CARRIER' AND v.IndicatorValue=s.Carrier "
                              'WHERE s.OrderID=%s', (order_id,))
    timeline = db().query('SELECT ChangedAt, StatusCode, StatusName FROM v_order_status_timeline WHERE OrderID=%s ORDER BY HistoryID', (order_id,))
    events = []
    if not user.is_customer:
        events = db().query("SELECT a.EventTime, a.TableName, a.RecordKey, a.Attribute, a.OldValue, a.NewValue, "
                            "COALESCE(u.LoginName, '(system)') AS ChangedBy, a.ActingSystem, a.ChangeSource, a.ChangeReason "
                            "FROM v_audit_grid a LEFT JOIN UserAccount u ON u.AccountID=a.ChangedByAccountID "
                            "WHERE a.RootEntity='Order' AND a.RootID=%s ORDER BY a.EventTime, a.TableName, a.HistoryID, a.Attribute",
                            (order_id,))
    actions = meta().actions(header['StatusCode'], user.role) if user.can('PROCEDURE', 'sp_order_action') else []
    value = sum((l['LineValue'] for l in lines), Decimal('0'))
    totals = {'value': value}
    if not user.is_customer:
        cost = sum((l['Quantity'] * l['AcceptedUnitCost'] for l in lines), Decimal('0'))
        totals.update(cost=cost, profit=value - cost)
    return ok(order=header, lines=lines, shipment=shipment, timeline=timeline, events=events, actions=actions, totals=totals,
              can_audit=user.can('SCREEN', 'AUDIT_TRAIL'))


@bp.post('/orders')
@requires('PROCEDURE', 'sp_place_order')
def place_order():
    data = body()
    delivery, errors = meta().validate('ORDER_SUBMIT', data.get('delivery') or {})
    reference = str(data.get('submission_reference') or '').strip()
    if not reference or len(reference) > 64:
        errors['submission_reference'] = 'A submission reference is required.'
    lines = data.get('lines')
    if not isinstance(lines, list) or not lines:
        errors['lines'] = 'Add at least one product.'
    else:
        try:
            lines = [{'product_id': int(l['product_id']), 'quantity': int(l['quantity'])} for l in lines]
            if any(l['quantity'] < 1 for l in lines):
                errors['lines'] = 'Quantities must be at least 1.'
        except (KeyError, TypeError, ValueError):
            errors['lines'] = 'Each line needs a product and a whole-number quantity.'
    if errors:
        return invalid(errors)
    result = write('sp_place_order', reference, delivery.get('recipient_name'), delivery.get('street_address'), delivery.get('city'),
                   delivery.get('region'), delivery.get('postal_code'), delivery.get('country'), json.dumps(lines))
    return ok(**result), 200 if result['result'].get('Replayed') else 201


@bp.post('/orders/<int:order_id>/actions/<action>')
@requires('PROCEDURE', 'sp_order_action')
def order_action(order_id, action):
    if not NAME.match(action):
        return invalid({'action': 'Unknown action.'})
    user = current_user()
    header = db().query_one('SELECT StatusCode, CustomerID FROM OrderHeader WHERE OrderID=%s', (order_id,))
    if header is None or (user.is_customer and header['CustomerID'] != user.account_id):
        record_denial('order_action', str(order_id), 'not_found:order')
        return jsonify(meta().error('not_found:order') | {'outcome': 'error'}), 404
    allowed = {a['action']: a for a in meta().actions(header['StatusCode'], user.role)}
    inputs = body().get('inputs') or {}
    if action in allowed and allowed[action]['form']:
        inputs, errors = meta().validate(allowed[action]['form'], inputs)
        if errors:
            return invalid(errors)
    # The procedure re-checks the transition, the role and the inputs under a row lock; a stale
    # page or a crafted request is rejected there with a clear code.
    return ok(**write('sp_order_action', order_id, action, json.dumps(inputs)))


# --- Products and stock ---------------------------------------------------------------------------

@bp.get('/products/<int:product_id>')
@requires('SCREEN', 'PRODUCTS', 'LOW_STOCK')
def product_detail(product_id):
    product = db().query_one('SELECT p.ProductID, p.ProductCode, p.ProductName, p.CategoryCode, p.CurrentUnitPrice, p.CurrentUnitCost, '
                             'p.IsActive, i.AvailableQuantity, i.LowStockThreshold FROM Product p JOIN Inventory i ON i.ProductID=p.ProductID '
                             'WHERE p.ProductID=%s', (product_id,))
    if product is None:
        return jsonify(meta().error('not_found:product') | {'outcome': 'error'}), 404
    adjustments = db().query('SELECT a.AdjustedAt, a.QuantityChange, a.BeforeQuantity, a.AfterQuantity, a.Reason, a.AdjustmentReference, '
                             'u.LoginName FROM StockAdjustment a JOIN UserAccount u ON u.AccountID=a.ActorAccountID '
                             'WHERE a.ProductID=%s ORDER BY a.AdjustedAt DESC, a.AdjustmentID DESC LIMIT 10', (product_id,))
    user = current_user()
    return ok(product=product, adjustments=adjustments,
              can_edit=user.can('PROCEDURE', 'sp_update_product'), can_adjust=user.can('PROCEDURE', 'sp_adjust_stock'))


@bp.post('/products')
@requires('PROCEDURE', 'sp_create_product')
def create_product():
    values, errors = meta().validate('PRODUCT_CREATE', body())
    if errors:
        return invalid(errors)
    return ok(**write('sp_create_product', values['product_code'], values['product_name'], values['category'], values['unit_price'],
                      values['unit_cost'], values['low_stock_threshold'])), 201


@bp.post('/products/<int:product_id>')
@requires('PROCEDURE', 'sp_update_product')
def update_product(product_id):
    values, errors = meta().validate('PRODUCT_EDIT', body())
    if errors:
        return invalid(errors)
    return ok(**write('sp_update_product', product_id, values['product_name'], values['category'], values['unit_price'],
                      values['unit_cost'], values['low_stock_threshold'], values['is_active']))


@bp.post('/products/<int:product_id>/stock-adjustments')
@requires('PROCEDURE', 'sp_adjust_stock')
def adjust_stock(product_id):
    values, errors = meta().validate('STOCK_ADJUST', body())
    if errors:
        return invalid(errors)
    return ok(**write('sp_adjust_stock', product_id, values['quantity_change'], values['reason'], values['adjustment_reference']))


# --- Accounts -------------------------------------------------------------------------------------

@bp.get('/accounts/<int:account_id>')
@requires('SCREEN', 'ACCOUNTS')
def account_detail(account_id):
    account = db().query_one('SELECT u.AccountID, u.LoginName, u.DisplayName, u.ContactEmail, u.RoleCode, u.IsActive, c.CustomerName '
                             'FROM UserAccount u LEFT JOIN Customer c ON c.CustomerID=u.AccountID WHERE u.AccountID=%s', (account_id,))
    if account is None:
        return jsonify(meta().error('not_found:account') | {'outcome': 'error'}), 404
    return ok(account=account, can_edit=current_user().can('PROCEDURE', 'sp_update_account'))


@bp.post('/accounts')
@requires('PROCEDURE', 'sp_create_account')
def create_account():
    from werkzeug.security import generate_password_hash
    values, errors = meta().validate('ACCOUNT_CREATE', body())
    if errors:
        return invalid(errors)
    password_hash = generate_password_hash(values['initial_password'], method='scrypt')
    return ok(**write('sp_create_account', values['login_name'], values['display_name'], values['contact_email'], password_hash,
                      values['role'], values.get('customer_name'))), 201


@bp.post('/accounts/<int:account_id>')
@requires('PROCEDURE', 'sp_update_account')
def update_account(account_id):
    stored = db().query_one('SELECT RoleCode AS role FROM UserAccount WHERE AccountID=%s', (account_id,))
    if stored is None:
        return jsonify(meta().error('not_found:account') | {'outcome': 'error'}), 404
    values, errors = meta().validate('ACCOUNT_EDIT', body(), stored)
    if errors:
        return invalid(errors)
    return ok(**write('sp_update_account', account_id, values['display_name'], values['contact_email'], values['is_active'],
                      values.get('customer_name')))


# --- Audit trail ----------------------------------------------------------------------------------

def audited_tables(entity):
    return db().query('SELECT TableName, RootKeyColumn FROM AuditedTable WHERE RootEntity=%s AND IsActive=1 ORDER BY DisplayOrder', (entity,))


@bp.get('/audit/record')
@requires('SCREEN', 'AUDIT_TRAIL')
def audit_record():
    """Every attribute change to one record, across all of its tables, as one timeline."""
    entity, record = request.args.get('entity', ''), request.args.get('id', '').strip()
    if not audited_tables(entity) or not record or len(record) > 100:
        return invalid({'id': 'Choose an entity and a record ID.'})
    numeric = record.isascii() and record.isdigit()  # isdigit() alone also accepts characters such as '²'
    events = db().query(AUDIT_RECORD_SQL.format(key='a.RootID=%s' if numeric else 'a.RootCode=%s'),
                        (entity, int(record) if numeric else record))
    return ok(entity=entity, id=record, events=events)


@bp.get('/audit/snapshot')
@requires('SCREEN', 'AUDIT_TRAIL')
def audit_snapshot():
    """The whole entity as it was at one moment: each of its tables read with the same as-of rule
    (ValidFrom <= T < ValidTo) from its history table."""
    entity, record = request.args.get('entity', ''), request.args.get('id', '').strip()
    try:
        as_of = datetime.fromisoformat(request.args.get('as_of', ''))
    except ValueError:
        return invalid({'as_of': 'Use a date and time such as 2026-11-26 14:05:00.'})
    tables = audited_tables(entity)
    if not tables or not record:
        return invalid({'id': 'Choose an entity and a record ID.'})
    snapshot = {}
    for t in tables:
        table, root_key = t['TableName'], t['RootKeyColumn']
        if not (re.fullmatch(r'[A-Za-z][A-Za-z0-9]*', table) and re.fullmatch(r'[A-Za-z][A-Za-z0-9]*', root_key)):
            continue
        key = [r['COLUMN_NAME'] for r in db().query(
            "SELECT COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s "
            "AND CONSTRAINT_NAME='PRIMARY' ORDER BY ORDINAL_POSITION", (table,))]
        rows = db().query(
            'SELECT * FROM `%sHistory` WHERE `%s`=%%s AND ValidFrom <= %%s AND (ValidTo IS NULL OR ValidTo > %%s) '
            "AND ChangeType<>'DELETE' ORDER BY HistoryID" % (table, root_key), (record, as_of, as_of))
        snapshot[table] = {'key': key, 'rows': rows}
    return ok(entity=entity, id=record, as_of=as_of, tables=snapshot)


# --- Metadata -------------------------------------------------------------------------------------

@bp.get('/metadata')
@requires('SCREEN', 'METADATA')
def metadata():
    q = db().query
    return ok(
        indicators=q('SELECT LookupName, Code, Description, DisplayOrder, IsActive FROM v_lookup ORDER BY LookupName, DisplayOrder, Code'),
        workflow=q("SELECT ActionCode, FromStatus, ToStatus, RoleCode, ActionLabel, FormCode, IsActive FROM WorkflowTransition "
                   "WHERE WorkflowName='ORDER' ORDER BY DisplayOrder, FromStatus, RoleCode"),
        forms=q('SELECT FormCode, FieldName, FieldLabel, InputType, IndicatorName, IsRequired, IsReadOnly, MaxLength, MinimumValue, '
                'MaximumValue, ShowWhenField, ShowWhenValue, IsActive FROM FormField ORDER BY FormCode, DisplayOrder'),
        entitlements=q('SELECT RoleCode, RoleName, AssetType, AssetName, Description FROM v_role_entitlement ORDER BY RoleCode, AssetType, AssetName'),
        errors=q('SELECT ErrorCode, ErrorClass, HttpStatus, UserMessage, CallerAction FROM ErrorCatalog ORDER BY ErrorClass, ErrorCode'),
        audited=q('SELECT TableName, RootEntity, RootKeyColumn, IsActive FROM AuditedTable ORDER BY DisplayOrder'),
        version=q('SELECT VersionTag, CommitSHA, AppliedAt, Description FROM SchemaVersion ORDER BY SchemaVersionID DESC'))


# --- Reports --------------------------------------------------------------------------------------

@bp.get('/reports/monthly-sales')
@requires('REPORT', 'MONTHLY_SALES')
def monthly_sales():
    """RQ-03: shipped merchandise value by UTC dispatch month, each order counted once."""
    try:
        start = date.fromisoformat(request.args.get('start', ''))
        end = date.fromisoformat(request.args.get('end', ''))
    except ValueError:
        return invalid({'start': 'Use dates in the form YYYY-MM-DD.'})
    if start > end:
        return invalid({'start': 'The start date must not be after the end date.'})
    rows = db().query(MONTHLY_SALES_SQL, (datetime.combine(start, day_start.min), datetime.combine(end + timedelta(days=1), day_start.min)))
    total = {'orders': sum(r['orders'] for r in rows), 'sales': sum((r['sales'] for r in rows), Decimal('0')),
             'profit': sum((r['profit'] for r in rows), Decimal('0'))}
    return ok(start=start, end=end, months=rows, total=total)


@bp.get('/warehouse/status')
@requires('REPORT', 'WAREHOUSE')
def warehouse_status():
    from warehouse import reports
    return ok(**reports.status(current_app.extensions['settings']))


@bp.post('/warehouse/sweep')
@requires('REPORT', 'WAREHOUSE')
def warehouse_sweep():
    from warehouse import sweep
    try:
        result = sweep.run_sweep(current_app.extensions['settings'], triggered_by=current_user().login)
    except Exception:  # the sweep rolled back and logged itself as FAILED; the reports keep the last good data
        current_app.logger.exception('warehouse sweep failed (%s)', g.context)
        info = meta().error('failed:sweep')
        return jsonify({'outcome': 'error', **info, 'reference': g.context}), info['status']
    return ok(sweep=result)


@bp.get('/warehouse/report/<name>')
@requires('REPORT', 'WAREHOUSE')
def warehouse_report(name):
    from warehouse import reports
    if name not in reports.REPORTS:
        return invalid({'name': 'Unknown report.'})
    return ok(**reports.run_report(current_app.extensions['settings'], name))
