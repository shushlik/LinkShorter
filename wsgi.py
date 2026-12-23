import sys
import os

# ⚠️ ЗАМЕНИ на свой путь после регистрации на PythonAnywhere
# Путь можно узнать во вкладке "Files" — он будет вида /home/твой_логин/имя_папки
path = '/home/твой_логин/URL_shortener'
if path not in sys.path:
    sys.path.insert(0, path)

os.environ['FLASK_APP'] = 'app.py'

from app import app as application

application.debug = False