"""Run the development server: python3 -m app"""
import os

from . import create_app

if __name__ == '__main__':
    create_app().run(host=os.environ.get('APP_HOST', '127.0.0.1'), port=int(os.environ.get('APP_PORT', '5000')), debug=False)
