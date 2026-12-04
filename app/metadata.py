"""Metadata the screens are generated from: lookups, forms, workflow actions, and the error catalog.

Nothing here is cached except the error catalog, so a row added to IndicatorValue, FormField or
WorkflowTransition shows up on the next page load with no code change and no restart.
"""
from decimal import Decimal, InvalidOperation
import re
import time

from .db import DatabaseError

INTEGER = re.compile(r'^-?[0-9]{1,10}$')
MONEY = re.compile(r'^[0-9]{1,8}(\.[0-9]{1,2})?$')
EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
PLACEHOLDER = re.compile(r'\{([a-z][a-z0-9_]*)\}')

# Used only when the database itself cannot be reached to read ErrorCatalog.
FALLBACK_ERRORS = {
    'unavailable': ('RETRYABLE', 503, 'The database is not available right now. Nothing was changed.',
                    'Wait a moment and retry. Saved data is not shown as empty.'),
    'unconfirmed': ('RETRYABLE', 503, 'We could not confirm whether the change was saved.',
                    'Check the record before retrying, and retry with the same reference.'),
    'unexpected': ('CRITICAL', 500, 'Something went wrong. The error has been recorded.', 'Stop and report it.'),
}


class Metadata:
    def __init__(self, db):
        self.db = db
        self._errors = None
        self._errors_loaded = 0.0

    # Lookups (the generic combo box source) -----------------------------------------------------

    def lookup(self, name, include_inactive=False):
        sql = ('SELECT Code AS code, Description AS description, IsActive AS active FROM v_lookup '
               'WHERE LookupName=%s' + ('' if include_inactive else ' AND IsActive=1') + ' ORDER BY DisplayOrder, Code')
        return self.db.query(sql, (name,))

    # Forms -----------------------------------------------------------------------------------------

    def form(self, code):
        rows = self.db.query(
            'SELECT FieldName, FieldLabel, InputType, IndicatorName, IsRequired, IsReadOnly, MaxLength, MinimumValue, '
            'MaximumValue, ShowWhenField, ShowWhenValue, HelpText FROM FormField WHERE FormCode=%s AND IsActive=1 '
            'ORDER BY DisplayOrder, FieldName', (code,))
        return [{
            'name': r['FieldName'], 'label': r['FieldLabel'], 'type': r['InputType'], 'lookup': r['IndicatorName'],
            'required': bool(r['IsRequired']), 'read_only': bool(r['IsReadOnly']), 'max_length': r['MaxLength'],
            'min': None if r['MinimumValue'] is None else str(r['MinimumValue']),
            'max': None if r['MaximumValue'] is None else str(r['MaximumValue']),
            'show_when': {'field': r['ShowWhenField'], 'value': r['ShowWhenValue']} if r['ShowWhenField'] else None,
            'help': r['HelpText'],
        } for r in rows]

    def validate(self, code, payload, stored=None):
        """Check a submission against its FormField rows, the same rules sp_validate_form applies.
        Returns (clean values, {field: message}). Read-only fields are never accepted from the
        browser; when a ShowWhen condition or a lookup depends on one, its value comes from the
        stored record (stored), never from the request."""
        fields = self.form(code)
        editable = {f['name']: f for f in fields if not f['read_only']}
        errors, clean = {}, {}
        if not isinstance(payload, dict):
            return {}, {'_form': 'The form could not be read.'}
        for key in payload:
            if key not in editable:
                errors[key] = 'This field is not part of the form.'
        values = {k: ('' if v is None else str(v).strip()) for k, v in payload.items() if k in editable}
        for f in fields:
            if f['read_only'] and stored and stored.get(f['name']) is not None:
                values[f['name']] = str(stored[f['name']])
        for name, f in editable.items():
            when = f['show_when']
            if when and values.get(when['field'], '') != when['value']:
                continue
            value = values.get(name, '')
            codes = None
            if f['type'] == 'SELECT':
                codes = {r['code'] for r in self.lookup(PLACEHOLDER.sub(lambda m: values.get(m.group(1), ''), f['lookup']))}
            # A list that depends on another field, such as REGION_{country}, need not exist for every choice of it.
            # Without one the field is optional, as sp_place_order treats it (a country without a state list).
            optional_list = f['type'] == 'SELECT' and not codes and bool(PLACEHOLDER.search(f['lookup']))
            if value == '':
                if f['required'] and not optional_list:
                    errors[name] = f['label'] + ' is required.'
                continue
            if f['max_length'] and len(value) > f['max_length']:
                errors[name] = '%s can be at most %d characters.' % (f['label'], f['max_length'])
            elif f['type'] == 'INTEGER' and not INTEGER.match(value):
                errors[name] = f['label'] + ' must be a whole number.'
            elif f['type'] == 'MONEY' and not MONEY.match(value):
                errors[name] = f['label'] + ' must be an amount with at most two decimal places.'
            elif f['type'] == 'EMAIL' and not EMAIL.match(value):
                errors[name] = f['label'] + ' must be an e-mail address.'
            elif f['type'] in ('INTEGER', 'MONEY') and not self._in_range(value, f):
                errors[name] = '%s must be between %s and %s.' % (f['label'], f['min'] or 'any', f['max'] or 'any')
            elif f['type'] == 'SELECT' and not optional_list and value not in codes:
                errors[name] = 'Choose a value for %s from the list.' % f['label']
            if name not in errors:
                clean[name] = value
        return clean, errors

    @staticmethod
    def _in_range(value, field):
        try:
            number = Decimal(value)
        except InvalidOperation:
            return False
        return not ((field['min'] is not None and number < Decimal(field['min'])) or
                    (field['max'] is not None and number > Decimal(field['max'])))

    # Workflow --------------------------------------------------------------------------------------

    def actions(self, status, role):
        """The order actions WorkflowTransition allows from this status for this role."""
        return [{'action': r['ActionCode'], 'label': r['ActionLabel'], 'form': r['FormCode'], 'to_status': r['ToStatus']}
                for r in self.db.query(
                    "SELECT ActionCode, ActionLabel, FormCode, ToStatus FROM WorkflowTransition WHERE WorkflowName='ORDER' "
                    "AND FromStatus=%s AND RoleCode=%s AND IsActive=1 ORDER BY DisplayOrder, ActionCode", (status, role))]

    # Error catalog ---------------------------------------------------------------------------------

    def error(self, code):
        """Class, HTTP status, message and caller action for a code: the exact code first, then the
        part before the colon, then 'unexpected'."""
        catalog = self._error_catalog()
        for candidate in (code, (code or '').split(':')[0], 'unexpected'):
            if candidate in catalog:
                cls, status, message, action = catalog[candidate]
                return {'code': code, 'class': cls, 'status': status, 'message': message, 'action': action}
        cls, status, message, action = FALLBACK_ERRORS['unexpected']
        return {'code': code, 'class': cls, 'status': status, 'message': message, 'action': action}

    def _error_catalog(self):
        if self._errors is None or time.monotonic() - self._errors_loaded > 30:
            try:
                rows = self.db.query('SELECT ErrorCode, ErrorClass, HttpStatus, UserMessage, CallerAction FROM ErrorCatalog')
                self._errors = {r['ErrorCode']: (r['ErrorClass'], r['HttpStatus'], r['UserMessage'], r['CallerAction']) for r in rows}
                self._errors_loaded = time.monotonic()
            except DatabaseError:
                return self._errors or FALLBACK_ERRORS
        return self._errors
