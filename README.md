# Flask Messenger

Веб-мессенджер: личные и групповые чаты, сообщения в реальном времени.

**Стек:** Python, Flask, Flask-SocketIO, SQLite, bcrypt, HTML/CSS/JS.

## Запуск

    pip install -r requirements.txt
    export SECRET_KEY="длинная-случайная-строка"
    python main.py

Откройте http://127.0.0.1:5000. Без `SECRET_KEY` ключ создаётся случайно,
и после перезапуска нужно войти заново.

Учебный проект: не предназначен для развёртывания в открытом интернете.
