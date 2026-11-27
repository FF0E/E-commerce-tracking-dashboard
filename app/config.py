"""Application settings, read from the environment (see build/config.example.env)."""
import os
import re
import secrets


class Settings:
    def __init__(self, environ=None):
        env = os.environ if environ is None else environ
        self.db_name = env.get('DB_NAME', 'ecommerce_demo')
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,19}', self.db_name):
            raise ValueError('DB_NAME must start with a letter and use at most 20 letters, digits or underscores.')
        self.db_host = env.get('DB_HOST', '127.0.0.1')
        self.db_port = int(env.get('DB_PORT', '3306'))
        self.db_user = env.get('DB_APP_USER', self.db_name + '_app')
        self.db_password = env.get('DB_APP_PASSWORD', '')
        self.db_ssl_ca = env.get('DB_SSL_CA')
        self.pool_size = int(env.get('DB_POOL_SIZE', '8'))
        # Sessions are signed with this key. Without one, a random key is used and sign-ins end on restart.
        self.secret_key = env.get('APP_SECRET_KEY') or secrets.token_hex(32)
        self.secret_key_is_random = 'APP_SECRET_KEY' not in env
        self.cookie_secure = env.get('APP_COOKIE_SECURE', '0') == '1'
        self.warehouse_dir = env.get('WAREHOUSE_DIR', os.path.join(os.path.dirname(os.path.dirname(__file__)), 'warehouse', 'data'))
        self.etl_user = env.get('DB_ETL_USER', self.db_name + '_etl')
        self.etl_password = env.get('DB_ETL_PASSWORD', '')
        self.log_file = env.get('APP_LOG_FILE', os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app.log'))

    def connection_settings(self, user=None, password=None):
        settings = dict(host=self.db_host, port=self.db_port, database=self.db_name,
                        user=user or self.db_user, password=self.db_password if password is None else password,
                        autocommit=True, connection_timeout=5)
        if self.db_host not in ('127.0.0.1', 'localhost', '::1'):
            if not self.db_ssl_ca:
                raise ValueError('Set DB_SSL_CA for a non-local MySQL connection.')
            settings.update(ssl_ca=self.db_ssl_ca, ssl_verify_cert=True, ssl_verify_identity=True)
        return settings
