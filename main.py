# Пометки в коде:
#   УЯЗВИМОСТЬ / ОШИБКА - что было не так
#   ИСПРАВЛЕНО          - как это решено
#   ОСТАЛОСЬ            - известное ограничение, не исправлялось

from flask import request, Flask, jsonify, session, render_template, redirect
from flask_socketio import SocketIO, emit, join_room
from contextlib import contextmanager
from urllib.parse import urlsplit
import os
import re
import secrets
import sqlite3
import time
import bcrypt

app = Flask(__name__)

# УЯЗВИМОСТЬ: ключ подписи сессий был записан в коде - по нему можно подделать вход.
# ИСПРАВЛЕНО: ключ берётся из окружения, иначе создаётся случайный.
app.secret_key = os.environ.get('SECRET_KEY') or secrets.token_hex(32)

# УЯЗВИМОСТЬ: не было защиты cookie сессии и ограничения размера запросов.
# ИСПРАВЛЕНО: cookie недоступна из JS и не уходит с чужих сайтов, тело запроса до 64 КБ.
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=os.environ.get('COOKIE_SECURE') == '1',
    MAX_CONTENT_LENGTH=64 * 1024,
)

# УЯЗВИМОСТЬ: CORS(supports_credentials=True) и cors_allowed_origins="*" позволяли
# любому сайту обращаться к API и сокету от имени вошедшего пользователя.
# ИСПРАВЛЕНО: flask-cors убран, сокет принимает только свой origin (по умолчанию).
socketio = SocketIO(app)

USERNAME_RE = re.compile(r'[A-Za-z0-9_]{3,32}')
MAX_MESSAGE = 4000
MAX_TITLE = 64

# УЯЗВИМОСТЬ: пароль можно было подбирать без ограничений.
# ИСПРАВЛЕНО: не больше 10 попыток входа или регистрации в минуту с одного адреса.
# ОСТАЛОСЬ: счётчик в памяти одного процесса; для продакшена нужен Redis.
attempts = {}


def too_many_attempts():
    now = time.time()
    recent = [t for t in attempts.get(request.remote_addr, []) if now - t < 60]
    recent.append(now)
    attempts[request.remote_addr] = recent
    return len(recent) > 10


# ОШИБКА: "with sqlite3.connect()" фиксирует транзакцию, но не закрывает соединение.
# ИСПРАВЛЕНО: общий контекстный менеджер, который закрывает его.
@contextmanager
def db():
    conn = sqlite3.connect('messages.db', timeout=5)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


# УЯЗВИМОСТЬ (главная): участие в чате не проверялось - подставив chat_id,
# любой мог читать чужую переписку и писать в неё.
# ИСПРАВЛЕНО: все обращения к чату проходят через эту проверку.
def member_role(cursor, chat_id, user_id):
    if not is_id(chat_id):
        return None
    cursor.execute('SELECT role FROM chat_members WHERE chat_id = ? AND user_id = ?', (chat_id, user_id))
    row = cursor.fetchone()
    return row[0] if row else None


def is_id(value):
    return type(value) is int and 0 < value < 2**63


# ОШИБКА: неверный или пустой JSON и не те типы полей приводили к ошибке 500.
# ИСПРАВЛЕНО: тело запроса читается безопасно, поля проверяются.
def json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def clean_text(value, limit):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if 0 < len(value) <= limit else None


# УЯЗВИМОСТЬ: чужой сайт мог отправить POST от имени пользователя (CSRF, например logout).
# ИСПРАВЛЕНО: в дополнение к SameSite проверяется заголовок Origin.
@app.before_request
def check_origin():
    origin = request.headers.get('Origin')
    if request.method == 'POST' and origin and urlsplit(origin).netloc != request.host:
        return jsonify({"error": "Invalid origin"}), 403


# УЯЗВИМОСТЬ: не было защитных заголовков (встраивание во фрейм, угадывание типа файла).
# ИСПРАВЛЕНО: заголовки добавляются ко всем ответам.
# ОСТАЛОСЬ: нет Content-Security-Policy, скрипт socket.io грузится с CDN без integrity.
@app.after_request
def security_headers(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'same-origin'
    return response


def init_db():
    with db() as conn:
        cursor = conn.cursor()
        cursor.execute('''CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER,
        sender_id INTEGER,
        text TEXT,
        timestamp REAL,
        type TEXT DEFAULT "message")
        ''')
        cursor.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE,
        password TEXT,
        display_name TEXT,
        about TEXT,
        avatar TEXT DEFAULT "/static/avatars/default.png")
        ''')
        cursor.execute('''CREATE TABLE IF NOT EXISTS chats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT,
        avatar TEXT DEFAULT "/static/avatars/default.png",
        is_group INTEGER DEFAULT 0,
        allows_members_to_add_users INTEGER DEFAULT 0,
        allows_members_to_edit_info INTEGER DEFAULT 0)
        ''')
        cursor.execute('''CREATE TABLE IF NOT EXISTS chat_members (
        chat_id INTEGER,
        user_id INTEGER,
        role TEXT DEFAULT "member")
        ''')
        # ОШИБКА: один пользователь мог попасть в чат дважды.
        # ИСПРАВЛЕНО: уникальный индекс (для новой базы данных).
        cursor.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_members ON chat_members (chat_id, user_id)')
        conn.commit()

# УЯЗВИМОСТЬ: по сокету можно было подписаться на любой чат и получать чужие сообщения.
# ИСПРАВЛЕНО: в комнату пускают только участника чата.
@socketio.on('join')
def handle_join(data):
    user_id = session.get('user_id')
    chat_id = data.get('chat_id') if isinstance(data, dict) else None
    if not user_id:
        return
    with db() as conn:
        if member_role(conn.cursor(), chat_id, user_id):
            join_room(f"chat_{chat_id}")


# УЯЗВИМОСТЬ: к сокету подключались и без входа.
# ИСПРАВЛЕНО: такое соединение отклоняется.
@socketio.on('connect')
def handle_connect():
    user_id = session.get('user_id')
    if not user_id:
        return False
    join_room(f"user_{user_id}")

@app.context_processor
def myself_data():
    user = session.get('user_id')
    if not user:
        return {}

    with db() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT username, avatar
            from users
            WHERE id = ?
            """, (user,))
        username, avatar = cursor.fetchone()
        return {
            "myself": {
                "username": username,
                "avatar": avatar
            }
        }

@app.route('/send', methods=['POST'])
def send():

    user_id = session.get('user_id')
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = json_body()
    chat_id = data.get('chat_id')
    # ОШИБКА: принимались пустые и сколь угодно длинные сообщения любого типа.
    # ИСПРАВЛЕНО: только непустая строка ограниченной длины.
    text = clean_text(data.get('text'), MAX_MESSAGE)
    if not text:
        return jsonify({"error": "Invalid message"}), 400
    timestamp = time.time()

    with db() as conn:
        cursor = conn.cursor()
        if not member_role(cursor, chat_id, user_id):  # см. member_role
            return jsonify({"error": "Forbidden"}), 403
        cursor.execute('INSERT INTO messages (chat_id, sender_id, text, timestamp) VALUES (?, ?, ?, ?)', (chat_id, user_id, text, timestamp))
        cursor.execute('SELECT username, avatar FROM users WHERE id = ?', (user_id,))
        username, avatar = cursor.fetchone()
        cursor.execute('SELECT user_id FROM chat_members WHERE chat_id = ?', (chat_id,))
        members = cursor.fetchall()
        conn.commit()

    socketio.emit(
        "new_message",
        {
            "chat_id": chat_id,
            "sender": username,
            "text": text,
            "avatar": avatar,
            "timestamp": timestamp,
            "type": "message"
        },
        to=f"chat_{chat_id}"
    )

    for member in members:
        socketio.emit(
            "chat_updated",
            # ОШИБКА: ключом было значение переменной, а не строка "chat_id".
            # ИСПРАВЛЕНО.
            {
                "chat_id": chat_id,
            },
            to=f"user_{member[0]}"
        )

    return jsonify({"status": "ok"})

@app.route('/messages', methods=['GET'])
def get_messages():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    chat_id = request.args.get('chat_id', type=int)

    with db() as conn:
        cursor = conn.cursor()
        if not member_role(cursor, chat_id, user_id):  # см. member_role
            return jsonify({"error": "Forbidden"}), 403
        cursor.execute('SELECT users.username, users.avatar, messages.text, messages.timestamp, messages.type FROM messages JOIN users ON messages.sender_id = users.id WHERE messages.chat_id=? ORDER BY timestamp', (chat_id,))
        rows = cursor.fetchall()
    messages = [
        {"sender": row[0], "text": row[2], "timestamp": row[3], "avatar": row[1], "type": row[4]}
        for row in rows
    ]

    return jsonify(messages)

@app.route('/chats', methods=['GET'])
def get_chats():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({"status": "error", "message": "unauthorized"}), 401

    with db() as conn:
        cursor = conn.cursor()

        cursor.execute("""
        SELECT
            c.id,
            c.title,
            c.is_group,
            c.avatar
        FROM chats c
        JOIN chat_members cm
        ON cm.chat_id = c.id
        WHERE cm.user_id = ?
        """, (user_id,))
        rows = cursor.fetchall()

        result = []

        for chat_id, title, is_group, chat_avatar in rows:
            if is_group:
                display_name = title
                avatar = chat_avatar
            else:
                cursor.execute("""
                SELECT users.username, users.avatar
                FROM users
                JOIN chat_members cm
                ON cm.user_id = users.id
                WHERE cm.chat_id = ?
                AND cm.user_id != ?""", (chat_id, user_id,))
                display_name, avatar = cursor.fetchone()

            cursor.execute("""
            SELECT text, timestamp, sender_id
            FROM messages
            WHERE chat_id = ?
            ORDER BY timestamp DESC
            LIMIT 1
            """, (chat_id,))
            msg = cursor.fetchone()

            if msg:
                cursor.execute("""
                SELECT username
                FROM users
                WHERE id = ?
                """, (msg[2],))
                sender_name = cursor.fetchone()[0]
            else:
                sender_name = ""

            result.append({
                "chat_id": chat_id,
                "name": display_name,
                "avatar": avatar,
                "sender": sender_name,
                "last_message": msg[0] if msg else "",
                "timestamp": msg[1] if msg else 0,
            })
    result.sort(key=lambda x: x["timestamp"], reverse=True)

    return jsonify(result)

@app.route('/chat_info/<int:chat_id>', methods=['GET'])
def get_chat_info(chat_id):
    user = session.get('user_id')
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    with db() as conn:
        cursor = conn.cursor()
        if not member_role(cursor, chat_id, user):  # см. member_role
            return jsonify({"error": "Forbidden"}), 403
        cursor.execute("""
        SELECT
            title,
            is_group,
            avatar
        from chats
        WHERE id = ?
        """, (chat_id,))
        title, is_group, avatar = cursor.fetchone()
        if is_group:
            cursor.execute("""
            SELECT COUNT(*)
            FROM chat_members
            WHERE chat_id = ?
            """, (chat_id,))
            members_count = cursor.fetchone()[0]

            return jsonify({
                "title": title,
                "is_group": True,
                "avatar": avatar,
                "members": members_count
            })
        else:
            cursor.execute("""
            SELECT users.username, users.avatar
            FROM users
            JOIN chat_members cm
            ON cm.user_id = users.id
            WHERE cm.chat_id = ?
            AND users.id != ?
            """, (chat_id, user))
            # ОШИБКА: fetchone()[0] брал одно поле вместо строки - личный чат падал.
            # ИСПРАВЛЕНО.
            username, avatar = cursor.fetchone()

            return jsonify({
                "title": username,
                "avatar": avatar,
                "is_group": False
            })

# ОСТАЛОСЬ: страница профиля не доделана - нет static/profile.js, данные не выводятся.
@app.route('/profile/<username>', methods=['GET'])
def profile(username):
    if not session.get('user_id'):
        return jsonify({"error": "Unauthorized"}), 401

    with db() as conn:
        row = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
    if not row:
        return jsonify({"error": "User not found"}), 404

    return render_template("profile.html")

@app.route('/my_profile', methods=['GET'])
def my_profile():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    with db() as conn:
        cursor = conn.cursor()
        cursor.execute("""
        SELECT 
            username,
            display_name,
            about,
            avatar
        FROM users
        -- ОШИБКА: колонки user_id в users нет, запрос падал. ИСПРАВЛЕНО: id.
        WHERE id = ?
        """, (user_id,))
        row = cursor.fetchone()

        return jsonify({
            "username": row[0],
            "display_name": row[1] or row[0],
            "about": row[2],
            "avatar": row[3],
        })

@app.route('/edit_profile', methods=['POST'])
def edit_profile():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = json_body()
    display_name = clean_text(data.get('display_name'), MAX_TITLE)
    about = data.get('about', '')
    if not display_name or not isinstance(about, str) or len(about) > 500:
        return jsonify({"error": "Invalid profile data"}), 400

    # ОШИБКА: лишняя запятая перед WHERE и несуществующая колонка user_id.
    # ИСПРАВЛЕНО: запрос исправлен.
    with db() as conn:
        conn.execute("UPDATE users SET display_name = ?, about = ? WHERE id = ?",
                     (display_name, about, user_id))

    return jsonify({"status": "ok"})

@app.route('/search_user', methods=['GET'])
def search_user():
    # УЯЗВИМОСТЬ: список пользователей был доступен без входа.
    # ИСПРАВЛЕНО: нужна авторизация.
    if not session.get('user_id'):
        return jsonify({"error": "Unauthorized"}), 401

    query = request.args.get('q', '')
    # УЯЗВИМОСТЬ: запросом "%" или "_" выгружалась вся база пользователей.
    # ИСПРАВЛЕНО: только допустимые в имени символы, "_" экранирован, не больше 20 строк.
    if not re.fullmatch(r'[A-Za-z0-9_]{1,32}', query):
        return jsonify([])

    with db() as conn:
        if query.isdigit() and is_id(int(query)):
            rows = conn.execute("SELECT id, username FROM users WHERE id = ?", (int(query),)).fetchall()
        else:
            pattern = "%" + query.replace("_", "\\_") + "%"
            rows = conn.execute("SELECT id, username FROM users WHERE username LIKE ? ESCAPE '\\' LIMIT 20",
                                (pattern,)).fetchall()

    return jsonify([{"id": row[0], "username": row[1]} for row in rows])

@app.route('/create_group', methods=['POST'])
def create_group():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = json_body()
    title = clean_text(data.get('title'), MAX_TITLE)
    members = data.get('members', [])
    # ОШИБКА: участники не проверялись - дубли и несуществующие id попадали в базу.
    # ИСПРАВЛЕНО: только список id существующих пользователей, без повторов.
    if not title or not isinstance(members, list) or len(members) > 100 or not all(map(is_id, members)):
        return jsonify({"error": "Invalid group data"}), 400
    members = set(members) - {user_id}

    with db() as conn:
        cursor = conn.cursor()
        cursor.execute("""
        INSERT INTO chats(title, is_group) VALUES (?, 1)""", (title,))

        chat_id = cursor.lastrowid

        cursor.execute("""
        INSERT INTO chat_members(chat_id, user_id, role)
        VALUES (?, ?, ?)
        """, (chat_id, user_id, "owner"))

        for member_id in members:
            if not cursor.execute("SELECT 1 FROM users WHERE id = ?", (member_id,)).fetchone():
                continue
            cursor.execute("""
            INSERT INTO chat_members(chat_id, user_id)
            VALUES (?, ?)
            """, (chat_id, member_id))

        timestamp = time.time()
        cursor.execute("""
                SELECT username
                from users
                where id = ?
                """, (user_id,))
        username = cursor.fetchone()[0]
        text = f"{username} create chat {title}"

        cursor.execute('INSERT INTO messages (chat_id, sender_id, text, timestamp, type) VALUES (?, ?, ?, ?, ?)',
                       (chat_id, user_id, text, timestamp, "system"))

        conn.commit()

    # ОШИБКА: событие уходило в комнату чата, где ещё никого нет.
    # ИСПРАВЛЕНО: участники уведомляются через личные комнаты.
    for member_id in members | {user_id}:
        socketio.emit("chat_updated", {"chat_id": chat_id}, to=f"user_{member_id}")
    return jsonify({"chat_id": chat_id})

@app.route('/add_member', methods=['POST'])
def add_member():
    user = session.get('user_id')
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    data = json_body()
    chat_id = data.get('chat_id')
    username = clean_text(data.get('username'), 32)
    with db() as conn:
        cursor = conn.cursor()
        # УЯЗВИМОСТЬ: посторонний мог добавить себя или кого угодно в любую группу.
        # ИСПРАВЛЕНО: добавлять может владелец, а участник - только если это разрешено в группе.
        role = member_role(cursor, chat_id, user)
        if not role:
            return jsonify({"error": "Forbidden"}), 403
        if role != "owner":
            allowed = cursor.execute("SELECT allows_members_to_add_users FROM chats WHERE id = ?",
                                     (chat_id,)).fetchone()
            if not allowed or not allowed[0]:
                return jsonify({"error": "Only the owner can add members"}), 403
        cursor.execute("""
        SELECT is_group
        FROM chats
        WHERE id = ?
        """, (chat_id,))
        chat = cursor.fetchone()
        if not chat:
            return jsonify({"error": "Chat not found"}), 404
        if not chat[0]:
            return jsonify({"error": "Cannot add members to private chat"}), 400

        cursor.execute("""
        SELECT id
        FROM users
        WHERE username = ?
        """, (username,))

        user_id = cursor.fetchone()
        if not user_id:
            return jsonify({"error": "User not found"}), 404
        user_id = user_id[0]

        cursor.execute("""
        SELECT 1
        FROM chat_members
        WHERE chat_id = ?
        AND user_id = ?
        """, (chat_id, user_id))

        if cursor.fetchone():
            return jsonify({"error": "User already in chat"}), 400

        timestamp = time.time()
        cursor.execute("""
        SELECT username
        from users
        where id = ?
        """, (user,))
        user1 = cursor.fetchone()[0]
        text = f"{user1} added {username} to chat"

        cursor.execute("""
        INSERT INTO chat_members(chat_id, user_id)
        VALUES (?, ?)
        """, (chat_id, user_id))
        cursor.execute('INSERT INTO messages (chat_id, sender_id, text, timestamp, type) VALUES (?, ?, ?, ?, ?)',
                       (chat_id, user, text, timestamp, "system"))
        conn.commit()

        cursor.execute('SELECT user_id FROM chat_members WHERE chat_id = ?', (chat_id,))
        members = cursor.fetchall()

    socketio.emit(
        "chat_info_updated", {
            "chat_id": chat_id,
        }, to=f"chat_{chat_id}"
    )

    for member in members:
        socketio.emit(
            "chat_updated",
            {
                "chat_id": chat_id,
            },
            to=f"user_{member[0]}"
        )
    socketio.emit(
        "new_message",
        {
            "chat_id": chat_id,
            "sender": user,
            "text": text,
            "timestamp": timestamp,
            "type": "system"
        },
        to=f"chat_{chat_id}"
    )

    return jsonify({"status": "ok"})

@app.route('/register', methods=['POST'])
def register():
    if too_many_attempts():
        return jsonify({"status": "error", "message": "Too many attempts"}), 429

    data = json_body()
    username = data.get('username')
    password = data.get('password')

    # УЯЗВИМОСТЬ: принимались любые имена (включая HTML-код) и пароли из одного символа.
    # ИСПРАВЛЕНО: имя по шаблону, пароль от 8 символов и до 72 байт (предел bcrypt).
    if not isinstance(username, str) or not USERNAME_RE.fullmatch(username):
        return jsonify({"status": "error", "message": "Username: 3-32 latin letters, digits or _"}), 400
    if not isinstance(password, str) or len(password) < 8 or len(password.encode()) > 72:
        return jsonify({"status": "error", "message": "Password: 8 to 72 characters"}), 400

    hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt())

    try:
        with db() as conn:
            user_id = conn.execute('INSERT INTO users (username, password) VALUES (?, ?)',
                                   (username, hashed)).lastrowid
    except sqlite3.IntegrityError:
        return jsonify({"status": "error", "message": "User already exists"}), 400

    return jsonify({"status": "ok", "user_id": user_id})


DUMMY_HASH = bcrypt.hashpw(b'dummy-password', bcrypt.gensalt())


@app.route('/login', methods=['POST'])
def login():
    if too_many_attempts():
        return jsonify({"status": "error", "message": "Too many attempts"}), 429

    data = json_body()
    username = data.get('username')
    password = data.get('password')
    if not isinstance(username, str) or not isinstance(password, str) or len(password.encode()) > 72:
        return jsonify({"status": "error", "message": "Invalid username or password"}), 401

    with db() as conn:
        row = conn.execute('SELECT id, password FROM users WHERE username = ?', (username,)).fetchone()

    # УЯЗВИМОСТЬ: разные ответы позволяли узнать, какие пользователи существуют.
    # ИСПРАВЛЕНО: один и тот же ответ, bcrypt выполняется в обоих случаях.
    user_id, hashed = row if row else (None, DUMMY_HASH)
    if not bcrypt.checkpw(password.encode(), hashed) or not user_id:
        return jsonify({"status": "error", "message": "Invalid username or password"}), 401

    # УЯЗВИМОСТЬ: прежнее содержимое сессии сохранялось после входа.
    # ИСПРАВЛЕНО: сессия очищается.
    session.clear()
    session['user_id'] = user_id
    return jsonify({"status": "ok"})

@app.route('/logout', methods=['POST'])
def logout():
    session.pop('user_id', None)
    return jsonify({"status": "ok"})

@app.route('/')
def index():
    if not session.get('user_id'):
        return redirect('/login_page')

    return render_template("index.html")

@app.route('/me', methods=['GET'])
def me():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({"status": "error", "message": "unauthorized"}), 401
    return jsonify({"user_id": user_id})

@app.route('/create_private_chat', methods=['POST'])
def create_private_chat():
    user1 = session.get('user_id')
    user2 = json_body().get('user_id')
    if not user1:
        return jsonify({"status": "error", "message": "unauthorized"}), 401
    # ОШИБКА: можно было создать чат с собой или с несуществующим id,
    # после чего список чатов переставал загружаться.
    # ИСПРАВЛЕНО: собеседник должен существовать и отличаться от вас.
    if not is_id(user2) or user2 == user1:
        return jsonify({"status": "error", "message": "invalid users"}), 400
    with db() as conn:
        if not conn.execute("SELECT 1 FROM users WHERE id = ?", (user2,)).fetchone():
            return jsonify({"status": "error", "message": "invalid users"}), 400

    with db() as conn:
        cursor = conn.cursor()
        cursor.execute("""
        SELECT cm1.chat_id
        FROM chat_members cm1
        JOIN chat_members cm2
        ON cm1.chat_id = cm2.chat_id
        
        JOIN chats c 
        ON c.id = cm1.chat_id
        WHERE cm1.user_id = ?
        AND cm2.user_id = ?
        AND c.is_group = 0
        """, (user1, user2))
        row = cursor.fetchone()
    if row:
        return jsonify({"chat_id": row[0]})

    with db() as conn:
        cursor = conn.cursor()
        cursor.execute("""INSERT INTO chats (title, is_group) VALUES (?, ?)""", (None, 0))
        chat_id = cursor.lastrowid
        # ОШИБКА: в таблице три колонки, а передавались два значения - чат не создавался.
        # ИСПРАВЛЕНО: колонки указаны явно.
        cursor.execute("""INSERT INTO chat_members (chat_id, user_id) VALUES (?, ?)""", (chat_id, user1))
        cursor.execute("""INSERT INTO chat_members (chat_id, user_id) VALUES (?, ?)""", (chat_id, user2))
        conn.commit()
    return jsonify({"chat_id": chat_id})

@app.route('/login_page')
def login_page():
    if session.get('user_id'):
        return redirect('/')
    return render_template("login.html")

# ОШИБКА: таблицы создавались только при запуске через "python main.py".
# ИСПРАВЛЕНО: инициализация выполняется и при импорте приложения.
init_db()

if __name__ == '__main__':
    # УЯЗВИМОСТЬ: сервер разработки по умолчанию был открыт всей сети (0.0.0.0).
    # ИСПРАВЛЕНО: только локальный адрес; другой задаётся переменной HOST.
    # ОСТАЛОСЬ: для продакшена нужен полноценный WSGI-сервер и HTTPS.
    socketio.run(app, host=os.environ.get('HOST', '127.0.0.1'), port=5000, allow_unsafe_werkzeug=True)
