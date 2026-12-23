from flask import Flask, render_template, request, redirect, url_for, abort, flash
from flask_login import (
    LoginManager, UserMixin, login_user, logout_user,
    login_required, current_user
)
from werkzeug.security import generate_password_hash, check_password_hash
from io import StringIO
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
import sqlite3
import secrets
import os
import re
import csv


app = Flask(__name__)

# Rate Limiter — защита от спама
limiter = Limiter(
    key_func=get_remote_address,  # Ограничиваем по IP
    app=app,
    default_limits=["200 per day", "50 per hour"],  # Общие лимиты на всё приложение
    storage_uri="memory://"  # Храним в памяти (быстро, но данные теряются при перезапуске)
)

# ⚠️ Для продакшена: сгенерируй свой ключ один раз и вставь сюда
# Команда: python -c "import secrets; print(secrets.token_hex(32))"
app.secret_key = '6623b0bdda7e62a2f18cf5cb416346c741c6de7b70cda20748ee464e8eba2df5'

# Абсолютный путь к базе — важно для PythonAnywhere
DB_NAME = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'links.db')

# --- Настройка Flask-Login ---
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'
login_manager.login_message = 'Пожалуйста, войдите в аккаунт'
login_manager.login_message_category = 'warning'


# ============================================================
# 🗄 БАЗА ДАННЫХ
# ============================================================

def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS users 
                        (id INTEGER PRIMARY KEY AUTOINCREMENT,
                         username TEXT UNIQUE NOT NULL,
                         password_hash TEXT NOT NULL)''')

        conn.execute('''CREATE TABLE IF NOT EXISTS links 
                        (short_code TEXT PRIMARY KEY, 
                         original_url TEXT NOT NULL,
                         owner_id INTEGER NOT NULL,
                         created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                         FOREIGN KEY (owner_id) REFERENCES users(id))''')

        conn.execute('''CREATE TABLE IF NOT EXISTS clicks 
                        (id INTEGER PRIMARY KEY AUTOINCREMENT,
                         short_code TEXT,
                         clicked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                         user_agent TEXT,
                         ip_address TEXT,
                         country TEXT,
                         FOREIGN KEY (short_code) REFERENCES links(short_code))''')
        
        conn.execute('''CREATE TABLE IF NOT EXISTS tags 
                        (id INTEGER PRIMARY KEY AUTOINCREMENT,
                         name TEXT UNIQUE NOT NULL)''')
        
        conn.execute('''CREATE TABLE IF NOT EXISTS link_tags 
                        (link_code TEXT,
                         tag_id INTEGER,
                         PRIMARY KEY (link_code, tag_id),
                         FOREIGN KEY (link_code) REFERENCES links(short_code),
                         FOREIGN KEY (tag_id) REFERENCES tags(id))''')


# ============================================================
# 👤 МОДЕЛЬ ПОЛЬЗОВАТЕЛЯ
# ============================================================

class User(UserMixin):
    def __init__(self, id, username):
        self.id = id
        self.username = username


@login_manager.user_loader
def load_user(user_id):
    with get_db() as conn:
        row = conn.execute('SELECT id, username FROM users WHERE id = ?', (user_id,)).fetchone()
    if row:
        return User(row['id'], row['username'])
    return None

@limiter.limit("5 per hour")
@app.route('/register', methods=['GET', 'POST'])
def register():
    # ... существующий код
    if current_user.is_authenticated:
        return redirect(url_for('my_links'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        if not username or not password:
            flash('Заполните все поля', 'danger')
            return redirect(url_for('register'))
        if len(username) < 3:
            flash('Логин должен быть не короче 3 символов', 'danger')
            return redirect(url_for('register'))
        if len(password) < 6:
            flash('Пароль должен быть не короче 6 символов', 'danger')
            return redirect(url_for('register'))

        with get_db() as conn:
            existing = conn.execute(
                'SELECT id FROM users WHERE username = ?', (username,)
            ).fetchone()
            if existing:
                flash('Такой логин уже занят', 'danger')
                return redirect(url_for('register'))

            password_hash = generate_password_hash(password)
            conn.execute(
                'INSERT INTO users (username, password_hash) VALUES (?, ?)',
                (username, password_hash)
            )
            conn.commit()

            user = conn.execute(
                'SELECT id, username FROM users WHERE username = ?', (username,)
            ).fetchone()
            login_user(User(user['id'], user['username']))
            flash(f'Добро пожаловать, {username}!', 'success')
            return redirect(url_for('my_links'))

    return render_template('register.html')

# ============================================================
# 🛠 ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ============================================================


def parse_user_agent(ua):
    if not ua:
        return ('❓ Неизвестно', '❓ Неизвестно')

    if 'iPad' in ua or 'Tablet' in ua:
        device = '📱 Планшет'
    elif 'Mobile' in ua or 'Android' in ua:
        device = '📱 Телефон'
    else:
        device = '💻 Компьютер'

    if 'Edg/' in ua:
        browser = '🌀 Edge'
    elif 'OPR/' in ua or 'Opera' in ua:
        browser = '🎭 Opera'
    elif 'SamsungBrowser' in ua:
        browser = '🌌 Samsung'
    elif 'Chrome/' in ua:
        browser = '🌐 Chrome'
    elif 'Firefox/' in ua:
        browser = '🦊 Firefox'
    elif 'Safari/' in ua:
        browser = '🍎 Safari'
    else:
        browser = '❓ Неизвестно'

    return (browser, device)

def get_country_by_ip(ip):
    # Проверяем, что это не приватный адрес
    if not ip or ip.startswith(('127.', '192.168.', '10.', '172.16.', '::1')):
        return '🏠 Локальная сеть'
    
    try:
        import requests
        response = requests.get(f'http://ip-api.com/json/{ip}', timeout=2)
        data = response.json()
        if data['status'] == 'success':
            return data.get('country', 'Неизвестно')
        return 'Неизвестно'
    except:
        return 'Неизвестно'

def get_or_create_tag(conn, tag_name):
    """Получить или создать тег, вернуть его ID."""
    tag_name = tag_name.strip().lower()
    if not tag_name:
        return None
    
    tag = conn.execute('SELECT id FROM tags WHERE name = ?', (tag_name,)).fetchone()
    if tag:
        return tag['id']
    
    conn.execute('INSERT INTO tags (name) VALUES (?)', (tag_name,))
    conn.commit()
    return conn.execute('SELECT id FROM tags WHERE name = ?', (tag_name,)).fetchone()['id']

def get_link_tags(conn, short_code):
    """Получить список тегов для ссылки."""
    tags = conn.execute('''
        SELECT t.name FROM tags t
        JOIN link_tags lt ON t.id = lt.tag_id
        WHERE lt.link_code = ?
    ''', (short_code,)).fetchall()
    return [tag['name'] for tag in tags]

def set_link_tags(conn, short_code, tag_names):
    """Установить теги для ссылки (заменить старые)."""
    # Удаляем старые теги
    conn.execute('DELETE FROM link_tags WHERE link_code = ?', (short_code,))
    
    # Добавляем новые
    for tag_name in tag_names:
        tag_id = get_or_create_tag(conn, tag_name)
        if tag_id:
            conn.execute('INSERT INTO link_tags (link_code, tag_id) VALUES (?, ?)', 
                        (short_code, tag_id))


# ============================================================
# 🔑 АВТОРИЗАЦИЯ
# ============================================================



@limiter.limit("10 per minute")
@limiter.limit("100 per hour")
@app.route('/', methods=['GET', 'POST'])
def index():
    short_url = None

    if request.method == 'POST':
        if not current_user.is_authenticated:
            flash('Войдите, чтобы сокращать ссылки', 'warning')
            return redirect(url_for('login'))

        original_url = request.form.get('url', '').strip()
        custom_code = request.form.get('custom_code', '').strip()

        if not original_url.startswith(('http://', 'https://')):
            flash('URL должен начинаться с http:// или https://', 'danger')
            return render_template('index.html', short_url=None)

        # Определяем короткий код
        if custom_code:
            if not re.match(r'^[a-zA-Z0-9_-]{3,20}$', custom_code):
                flash('Код должен содержать 3-20 символов: буквы, цифры, дефис или подчёркивание', 'danger')
                return render_template('index.html', short_url=None)
            
            with get_db() as conn:
                existing = conn.execute(
                    'SELECT short_code FROM links WHERE short_code = ?', (custom_code,)
                ).fetchone()
                if existing:
                    flash('Этот код уже занят, попробуйте другой', 'danger')
                    return render_template('index.html', short_url=None)
            
            short_code = custom_code
        else:
            short_code = secrets.token_urlsafe(6)

        with get_db() as conn:
            conn.execute(
                'INSERT INTO links (short_code, original_url, owner_id) VALUES (?, ?, ?)',
                (short_code, original_url, current_user.id)
            )
            
            tags_input = request.form.get('tags', '').strip()
            if tags_input:
                tag_names = [t.strip() for t in tags_input.split(',') if t.strip()]
                set_link_tags(conn, short_code, tag_names)
            
            conn.commit()

        short_url = request.host_url + short_code

    return render_template('index.html', short_url=short_url)


@limiter.limit("10 per 15 minutes")
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('my_links'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        with get_db() as conn:
            user_row = conn.execute(
                'SELECT id, username, password_hash FROM users WHERE username = ?',
                (username,)
            ).fetchone()

        if user_row and check_password_hash(user_row['password_hash'], password):
            login_user(User(user_row['id'], user_row['username']))
            flash(f'С возвращением, {username}!', 'success')
            next_page = request.args.get('next')
            return redirect(next_page or url_for('my_links'))
        else:
            flash('Неверный логин или пароль', 'danger')

    return render_template('login.html')


@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('Вы вышли из аккаунта', 'info')
    return redirect(url_for('index'))


# ============================================================
# 🔗 ССЫЛКИ (CRUD)
# ============================================================

@app.route('/links')
@login_required
def my_links():
    search = request.args.get('search', '').strip()
    tag_filter = request.args.get('tag', '').strip()
    
    with get_db() as conn:
        query = '''
            SELECT l.short_code, l.original_url, l.created_at, COUNT(c.id) as clicks 
            FROM links l 
            LEFT JOIN clicks c ON l.short_code = c.short_code 
            WHERE l.owner_id = ?
        '''
        params = [current_user.id]
        
        if search:
            query += ' AND (l.original_url LIKE ? OR l.short_code LIKE ?)'
            search_pattern = f'%{search}%'
            params.extend([search_pattern, search_pattern])
        
        if tag_filter:
            query += ''' AND l.short_code IN (
                SELECT lt.link_code FROM link_tags lt
                JOIN tags t ON lt.tag_id = t.id
                WHERE t.name = ?
            )'''
            params.append(tag_filter)
        
        query += ' GROUP BY l.short_code ORDER BY clicks DESC, l.created_at DESC'
        
        links = conn.execute(query, params).fetchall()
        
        links_with_tags = []
        for link in links:
            tags = get_link_tags(conn, link['short_code'])
            links_with_tags.append({
                'short_code': link['short_code'],
                'original_url': link['original_url'],
                'created_at': link['created_at'],
                'clicks': link['clicks'],
                'tags': tags
            })
        
        all_tags = conn.execute('''
            SELECT DISTINCT t.name FROM tags t
            JOIN link_tags lt ON t.id = lt.tag_id
            JOIN links l ON lt.link_code = l.short_code
            WHERE l.owner_id = ?
            ORDER BY t.name
        ''', (current_user.id,)).fetchall()
        all_tags = [tag['name'] for tag in all_tags]

    return render_template('links.html', 
                          links=links_with_tags, 
                          search=search, 
                          tag_filter=tag_filter,
                          all_tags=all_tags)


@limiter.limit("20 per minute")
@app.route('/edit/<short_code>', methods=['GET', 'POST'])
@login_required
def edit_link(short_code):
    with get_db() as conn:
        link = conn.execute(
            'SELECT short_code, original_url, owner_id FROM links WHERE short_code = ?',
            (short_code,)
        ).fetchone()

        if not link:
            abort(404)
        if link['owner_id'] != current_user.id:
            abort(403)

        if request.method == 'POST':
            new_url = request.form.get('url', '').strip()

            if not new_url:
                flash('URL не может быть пустым', 'danger')
                return redirect(url_for('edit_link', short_code=short_code))
            if not new_url.startswith(('http://', 'https://')):
                flash('URL должен начинаться с http:// или https://', 'danger')
                return redirect(url_for('edit_link', short_code=short_code))

            conn.execute(
                'UPDATE links SET original_url = ? WHERE short_code = ?',
                (new_url, short_code)
            )
            conn.commit()

            flash('Ссылка успешно обновлена!', 'success')
            return redirect(url_for('my_links'))

    return render_template('edit.html', link=link)


@limiter.limit("20 per minute")
@app.route('/delete/<short_code>', methods=['POST'])
@login_required
def delete_link(short_code):
    with get_db() as conn:
        link = conn.execute(
            'SELECT owner_id FROM links WHERE short_code = ?', (short_code,)
        ).fetchone()

        if not link or link['owner_id'] != current_user.id:
            abort(403)

        conn.execute('DELETE FROM clicks WHERE short_code = ?', (short_code,))
        conn.execute('DELETE FROM links WHERE short_code = ?', (short_code,))
        conn.commit()

    flash('Ссылка удалена', 'success')
    return redirect(url_for('my_links'))

@app.route('/export/<short_code>')
@login_required
def export_stats(short_code):
    with get_db() as conn:
        link = conn.execute(
            'SELECT owner_id FROM links WHERE short_code = ?', (short_code,)
        ).fetchone()
        
        if not link or link['owner_id'] != current_user.id:
            abort(403)
        
        clicks = conn.execute('''
            SELECT clicked_at, user_agent, ip_address, country 
            FROM clicks 
            WHERE short_code = ? 
            ORDER BY clicked_at DESC
        ''', (short_code,)).fetchall()
    
    output = StringIO()
    writer = csv.writer(output)
    
    # Заголовки
    writer.writerow(['Время', 'Браузер', 'Устройство', 'Страна', 'IP'])
    
    # Данные
    for click in clicks:
        clicked_at, ua, ip, country = click['clicked_at'], click['user_agent'], click['ip_address'], click['country']
        browser, device = parse_user_agent(ua)
        writer.writerow([clicked_at, browser, device, country, ip])
    
    response = app.response_class(
        response=output.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment; filename=stats_{short_code}.csv'}
    )
    
    return response

# ============================================================
# 📊 СТАТИСТИКА
# ============================================================

@app.route('/stats/<short_code>')
@login_required
def show_stats(short_code):
    with get_db() as conn:
        link_info = conn.execute(
            'SELECT original_url, created_at, owner_id FROM links WHERE short_code = ?',
            (short_code,)
        ).fetchone()
        
        if not link_info:
            abort(404)
        if link_info['owner_id'] != current_user.id:
            abort(403)
        
        original_url = link_info['original_url']
        created_at = link_info['created_at']
        
        total_clicks = conn.execute(
            'SELECT COUNT(*) as cnt FROM clicks WHERE short_code = ?', (short_code,)
        ).fetchone()['cnt']
        
        first_click, last_click = conn.execute('''
            SELECT MIN(clicked_at), MAX(clicked_at) 
            FROM clicks WHERE short_code = ?
        ''', (short_code,)).fetchone()
        
        daily_stats = conn.execute('''
            SELECT DATE(clicked_at) as click_date, COUNT(*) as count 
            FROM clicks WHERE short_code = ? 
            GROUP BY DATE(clicked_at) ORDER BY click_date
        ''', (short_code,)).fetchall()
        
        all_clicks = conn.execute('''
            SELECT clicked_at, user_agent, ip_address, country 
            FROM clicks WHERE short_code = ? 
            ORDER BY clicked_at DESC
        ''', (short_code,)).fetchall()
    
    browser_counts = {}
    device_counts = {}
    country_counts = {}
    recent_clicks = []
    
    for row in all_clicks:
        clicked_at, ua, ip, country = row['clicked_at'], row['user_agent'], row['ip_address'], row['country']
        browser, device = parse_user_agent(ua)
        
        browser_counts[browser] = browser_counts.get(browser, 0) + 1
        device_counts[device] = device_counts.get(device, 0) + 1
        country_counts[country] = country_counts.get(country, 0) + 1
        
        if len(recent_clicks) < 10:
            recent_clicks.append({
                'time': clicked_at,
                'browser': browser,
                'device': device,
                'country': country
            })
    
    browser_stats = sorted(browser_counts.items(), key=lambda x: x[1], reverse=True)
    device_stats = sorted(device_counts.items(), key=lambda x: x[1], reverse=True)
    country_stats = sorted(country_counts.items(), key=lambda x: x[1], reverse=True)
    max_clicks = max((row['count'] for row in daily_stats), default=0)
    
    return render_template('stats.html',
                          short_code=short_code,
                          original_url=original_url,
                          created_at=created_at,
                          total_clicks=total_clicks,
                          first_click=first_click,
                          last_click=last_click,
                          daily_stats=daily_stats,
                          recent_clicks=recent_clicks,
                          browser_stats=browser_stats,
                          device_stats=device_stats,
                          country_stats=country_stats,
                          max_clicks=max_clicks)


# ============================================================
# 🔀 РЕДИРЕКТ (должен быть ПОСЛЕДНИМ!)
# ============================================================

def get_client_ip():
    """Возвращает реальный IP клиента с учётом прокси."""
    # Если есть заголовок от прокси (после деплоя) — берём оттуда
    forwarded = request.headers.get('X-Forwarded-For')
    if forwarded:
        # Формат: "клиент, прокси1, прокси2" — берём первого
        return forwarded.split(',')[0].strip()
    # Иначе локальный запуск
    return request.remote_addr


@app.route('/<short_code>')
def redirect_to_url(short_code):
    with get_db() as conn:
        cursor = conn.execute('SELECT original_url FROM links WHERE short_code = ?', (short_code,))
        result = cursor.fetchone()
        
        if result:
            # Получаем IP и User-Agent
            user_agent = request.headers.get('User-Agent', '')
            ip_address = get_client_ip()
            
            # Определяем страну
            country = get_country_by_ip(ip_address)
            
            # Записываем клик с геолокацией
            conn.execute(
                'INSERT INTO clicks (short_code, user_agent, ip_address, country) VALUES (?, ?, ?, ?)',
                (short_code, user_agent, ip_address, country)
            )
            conn.commit()
            return redirect(result['original_url'])
        else:
            abort(404)


if __name__ == '__main__':
    init_db()
    app.run(debug=True)

@app.errorhandler(429)
def ratelimit_handler(e):
    """Красивое сообщение при превышении лимита."""
    flash(f'⏰ Слишком много запросов. Попробуйте через {e.retry_after} секунд.', 'danger')
    return redirect(request.referrer or url_for('index'))