"""Database access for the application service.

The application connects with its own MySQL account (the system identity). It reads with plain
parameterized SELECTs and changes data only by calling public procedures. Every failure is turned
into a code from the ErrorCatalog table, so callers get a class, an HTTP status, a message, and a
next step instead of a raw database error.
"""
import logging
import threading
import time

import mysql.connector
from mysql.connector import pooling

log = logging.getLogger('app.db')

# Connection problems: nothing reached the database, or we cannot tell whether it did.
CONNECTION_ERRNOS = {1040, 2002, 2003, 2005, 2006, 2013, 2055}
# Temporary contention: the transaction was rolled back and may be retried with the same reference.
RETRYABLE_ERRNOS = {1205, 1213}


class DatabaseError(Exception):
    """A database failure expressed as an ErrorCatalog code (for example 'conflict:status')."""

    def __init__(self, code, errno=None, detail=None):
        super().__init__(code)
        self.code = code
        self.errno = errno
        self.detail = detail


class Database:
    def __init__(self, settings):
        self.settings = settings
        self._pool = None
        self._lock = threading.Lock()

    def _get_pool(self):
        # Created on first use, so the application starts (and reports "unavailable") while MySQL is down.
        if self._pool is None:
            with self._lock:
                if self._pool is None:
                    self._pool = pooling.MySQLConnectionPool(
                        pool_name='app', pool_size=self.settings.pool_size, pool_reset_session=True,
                        **self.settings.connection_settings())
        return self._pool

    def _connect(self):
        try:
            connection = self._get_pool().get_connection()
            cursor = connection.cursor()
            cursor.execute("SET NAMES utf8mb4 COLLATE utf8mb4_0900_bin, time_zone='+00:00'")
            cursor.close()
            return connection
        except mysql.connector.Error as exc:
            log.warning('database unavailable: errno=%s', getattr(exc, 'errno', None))
            raise DatabaseError('unavailable', getattr(exc, 'errno', None)) from exc

    def query(self, sql, params=()):
        """Rows of a read-only query as dictionaries."""
        connection = self._connect()
        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(sql, params)
            rows = cursor.fetchall()
            cursor.close()
            return rows
        except mysql.connector.Error as exc:
            raise self._translate(exc, write=False) from exc
        finally:
            self._release(connection)

    @staticmethod
    def _release(connection):
        """Give a connection back to the pool. One that broke during the call cannot be reset; the pool
        reconnects it on its next use, and the caller still gets the original error (such as 'unconfirmed')."""
        try:
            connection.close()
        except mysql.connector.Error:
            log.warning('a broken connection went back to the pool; it reconnects on its next use')

    def query_one(self, sql, params=()):
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def try_write(self, sql, params=()):
        """Run one write statement inside a transaction that is always rolled back, and return MySQL's
        refusal as (errno, message), or None if MySQL accepted it. Only the Control page uses this, to
        show that the application account cannot change tables directly."""
        connection = self._connect()
        try:
            connection.start_transaction()
            cursor = connection.cursor()
            try:
                cursor.execute(sql, params)
                return None
            except mysql.connector.Error as exc:
                return getattr(exc, 'errno', None), getattr(exc, 'msg', str(exc))
            finally:
                cursor.close()
        finally:
            try:
                connection.rollback()
            finally:
                self._release(connection)

    def call(self, name, *args, retry=True):
        """Call a procedure and return the rows of its result sets. A deadlock or lock timeout is
        retried once: the procedure rolled back, and its reference makes a retry safe."""
        try:
            return self._call_once(name, args)
        except DatabaseError as exc:
            if retry and exc.errno in RETRYABLE_ERRNOS:
                time.sleep(0.2)
                return self._call_once(name, args)
            raise

    def _call_once(self, name, args):
        connection = self._connect()
        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute('CALL %s(%s)' % (name, ', '.join(['%s'] * len(args))), args)
            rows = []
            while True:
                if cursor.with_rows:
                    rows.extend(cursor.fetchall())
                if not cursor.nextset():
                    break
            cursor.close()
            return rows
        except mysql.connector.Error as exc:
            raise self._translate(exc, write=True) from exc
        finally:
            self._release(connection)

    @staticmethod
    def _translate(exc, write):
        errno = getattr(exc, 'errno', None)
        if errno == 1644:
            # SIGNAL SQLSTATE '45000': the message is the catalog code.
            return DatabaseError(exc.msg, errno)
        if errno in CONNECTION_ERRNOS:
            # The connection broke after the request was sent: the outcome of a write is unknown.
            return DatabaseError('unconfirmed' if write else 'unavailable', errno)
        if errno in RETRYABLE_ERRNOS:
            return DatabaseError('mysql:%d' % errno, errno)
        if errno is not None:
            return DatabaseError('mysql:%d' % errno, errno, getattr(exc, 'msg', None))
        return DatabaseError('unexpected', None, str(exc))
