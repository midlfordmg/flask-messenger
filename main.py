from flask import request, Flask, jsonify, send_from_directory, session, render_template, redirect
from flask_socketio import SocketIO, emit, join_room
from flask_cors import CORS
import os
import secrets
import sqlite3
import time
import bcrypt

app = Flask(__name__)
CORS(app, supports_credentials=True)
app.secret_key = os.environ.get('SECRET_KEY') or secrets.token_hex(32)
socketio = SocketIO(app, cors_allowed_origins="*")

def init_db():
    with sqlite3.connect('messages.db') as conn:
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
        conn.commit()

@socketio.on('join')
def handle_join(data):
    chat_id = data['chat_id']
    join_room(f"chat_{chat_id}")

@socketio.on('connect')
def handle_connect():
    user_id = session.get('user_id')

    if user_id:
        join_room(f"user_{user_id}")

@app.context_processor
def myself_data():
    user = session.get('user_id')
    if not user:
        return {}

    with sqlite3.connect('messages.db') as conn:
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

    data = request.json
    chat_id = data.get('chat_id')
    text = data.get('text')
    timestamp = time.time()

    with sqlite3.connect('messages.db') as conn:
        cursor = conn.cursor()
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
            {
                chat_id: chat_id,
            },
            to=f"user_{member[0]}"
        )

    return jsonify({"status": "ok"})

@app.route('/messages', methods=['GET'])
def get_messages():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    chat_id = request.args.get('chat_id')

    with sqlite3.connect('messages.db') as conn:
        cursor = conn.cursor()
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

    with sqlite3.connect('messages.db') as conn:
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

    with sqlite3.connect('messages.db') as conn:
        cursor = conn.cursor()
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
            username, avatar = cursor.fetchone()[0]

            return jsonify({
                "title": username,
                "avatar": avatar,
                "is_group": False
            })

@app.route('/profile/<username>', methods=['GET'])
def profile(username):
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    with (sqlite3.connect('messages.db') as conn):
        cursor = conn.cursor()
        cursor.execute("""
        SELECT 
            id,
            username,
            display_name,
            about,
            avatar
        from users
        where username = ?
        """, (username,))

        row = cursor.fetchone()
        if not row:
            return jsonify({
                "error": "User not found",
            }), 404


        return render_template("profile.html")
        # jsonify({
        #     "id": row[0],
        #     "username": row[1],
        #     "display_name": row[2] or row[1],
        #     "about": row[3] or "",
        #     "avatar": row[4]
        # })

@app.route('/my_profile', methods=['GET'])
def my_profile():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    with sqlite3.connect('messages.db') as conn:
        cursor = conn.cursor()
        cursor.execute("""
        SELECT 
            username,
            display_name,
            about,
            avatar
        FROM users
        WHERE user_id = ?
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

    data = request.json

    display_name = data['display_name']
    about = data['about']

    with sqlite3.connect('messages.db') as conn:
        cursor = conn.cursor()
        cursor.execute("""
        UPDATE users
        SET display_name = ?,
        about = ?,
        WHERE user_id = ?
        """, (display_name, about, user_id))

    return jsonify({
        "status": "ok"
    }), 200

@app.route('/search_user', methods=['GET'])
def search_user():
    query = request.args.get('q')
    if not query:
        return jsonify([])

    with (sqlite3.connect('messages.db') as conn):
        cursor = conn.cursor()
        if query.isdigit():
            cursor.execute("""
            SELECT id, username FROM users WHERE id = ?""", (query,))
        else:
            cursor.execute("""
            SELECT id, username FROM users WHERE username LIKE ?""", (f"%{query}%",))

    users = [{"id": row[0], "username": row[1]} for row in cursor.fetchall()]
    return jsonify(users)

@app.route('/create_group', methods=['POST'])
def create_group():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.json

    title = data['title']
    members = data['members']

    with sqlite3.connect('messages.db') as conn:
        cursor = conn.cursor()
        cursor.execute("""
        INSERT INTO chats(title, is_group) VALUES (?, 1)""", (title,))

        chat_id = cursor.lastrowid

        cursor.execute("""
        INSERT INTO chat_members(chat_id, user_id, role)
        VALUES (?, ?, ?)
        """, (chat_id, user_id, "owner"))

        for member_id in members:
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

    socketio.emit(
        "new_message",
        {
            "chat_id": chat_id,
            "sender": user_id,
            "text": text,
            "timestamp": timestamp,
            "type": "system"
        },
        to=f"chat_{chat_id}"
    )
    return jsonify({"chat_id": chat_id})

@app.route('/add_member', methods=['POST'])
def add_member():
    user = session.get('user_id')
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.json
    chat_id = data.get('chat_id')
    username = data.get('username')
    with sqlite3.connect('messages.db') as conn:
        cursor = conn.cursor()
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
    data = request.json
    username = data.get('username')
    password = data.get('password')

    if not username or not password:
        return jsonify({"status": "error", "message": "username or password is required"}), 400

    hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt())

    try:
        with sqlite3.connect('messages.db') as conn:
            cursor = conn.cursor()
            cursor.execute('INSERT INTO users (username, password) VALUES (?, ?)', (username, hashed))
            conn.commit()
            user_id = cursor.lastrowid

        return jsonify({"status": "ok", "user_id": user_id})

    except sqlite3.IntegrityError:
        return jsonify({"status": "error", "message": "user already exists"}), 400

@app.route('/login', methods=['POST'])
def login():
    data = request.json
    username = data.get('username')
    password = data.get('password')
    if not username or not password:
        return jsonify({"status": "error", "message": "Username and password is required"}), 400

    with sqlite3.connect('messages.db') as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT id, password FROM users WHERE username = ?', (username,))
        row = cursor.fetchone()
    if not row:
        return jsonify({"status": "error", "message": "User does not exist"}), 404

    user_id, hashed = row
    if bcrypt.checkpw(password.encode(), hashed):
        session['user_id'] = user_id
        return jsonify({"status": "ok"})
    else:
        return jsonify({"status": "error", "message": "Invalid password"}), 401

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
    user2 = request.json.get('user_id')
    if not user1 or not user2:
        return jsonify({"status": "error", "message": "invalid users"}), 400

    with sqlite3.connect('messages.db') as conn:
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

    with sqlite3.connect('messages.db') as conn:
        cursor = conn.cursor()
        cursor.execute("""INSERT INTO chats (title, is_group) VALUES (?, ?)""", (None, 0))
        chat_id = cursor.lastrowid
        cursor.execute("""INSERT INTO chat_members VALUES (?, ?)""", (chat_id, user1))
        cursor.execute("""INSERT INTO chat_members VALUES (?, ?)""", (chat_id, user2))
        conn.commit()
    return jsonify({"chat_id": chat_id})

@app.route('/login_page')
def login_page():
    if session.get('user_id'):
        return redirect('/')
    return render_template("login.html")

if __name__ == '__main__':
    init_db()
    socketio.run(app, host='0.0.0.0', port=5000, allow_unsafe_werkzeug=True)