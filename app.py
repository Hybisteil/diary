import os
import sqlite3
from datetime import datetime
from flask import Flask, render_template_string, request, redirect, url_for, session, send_from_directory
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = 'super_secret_key_for_lab'  # Для сессий (авторизации)
UPLOAD_FOLDER = 'uploads'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# --- РАБОТА С БАЗОЙ ДАННЫХ (SQLite) ---
def get_db():
    conn = sqlite3.connect('database.db')
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE,
                password TEXT,
                role TEXT
            );
            CREATE TABLE IF NOT EXISTS subjects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT
            );
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject_id INTEGER,
                title TEXT,
                description TEXT,
                admin_file TEXT,
                FOREIGN KEY (subject_id) REFERENCES subjects (id)
            );
            CREATE TABLE IF NOT EXISTS submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER,
                user_id INTEGER,
                file_path TEXT,
                timestamp TEXT,
                FOREIGN KEY (task_id) REFERENCES tasks (id),
                FOREIGN KEY (user_id) REFERENCES users (id)
            );
        ''')
        # Создаем тестовых пользователей (admin и student)
        try:
            conn.execute("INSERT INTO users (username, password, role) VALUES ('admin', 'admin', 'admin')")
            conn.execute("INSERT INTO users (username, password, role) VALUES ('student', 'student', 'user')")
            conn.execute("INSERT INTO subjects (name) VALUES ('Математика'), ('Русский язык')")
            conn.commit()
        except sqlite3.IntegrityError:
            pass # Если уже есть, не добавляем

init_db()

# --- HTML ШАБЛОНЫ (Внутри кода для простоты) ---
BASE_HTML = """
<!DOCTYPE html>
<html>
<head>
    <title>Детсад-Солнышко Lab9</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
</head>
<body class="bg-light">
    <nav class="navbar navbar-dark bg-dark mb-4">
        <div class="container">
            <a class="navbar-brand" href="/">Электронный дневник</a>
            <div>
                {% if session.get('user_id') %}
                    <span class="text-white me-3">{{ session['role'] }}: {{ session['username'] }}</span>
                    <a href="/logout" class="btn btn-outline-light btn-sm">Выйти</a>
                {% endif %}
            </div>
        </div>
    </nav>
    <div class="container">
        {% with messages = get_flashed_messages() %}
            {% if messages %}
                {% for message in messages %}
                    <div class="alert alert-info">{{ message }}</div>
                {% endfor %}
            {% endif %}
        {% endwith %}
        {% block content %}{% endblock %}
    </div>
</body>
</html>
"""

# --- МАРШРУТЫ (ЛОГИКА) ---

@app.route('/', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        db = get_db()
        user = db.execute('SELECT * FROM users WHERE username = ? AND password = ?', (username, password)).fetchone()
        if user:
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['role'] = user['role']
            return redirect(url_for('dashboard'))
        return render_template_string(BASE_HTML + "<h3>Неверный логин или пароль</h3><a href='/'>Назад</a>")
    
    form = """
    <div class="row justify-content-center mt-5">
        <div class="col-md-4">
            <div class="card shadow">
                <div class="card-body">
                    <h3 class="card-title text-center">Вход</h3>
                    <form method="POST">
                        <input type="text" name="username" class="form-control mb-2" placeholder="Логин" required>
                        <input type="password" name="password" class="form-control mb-2" placeholder="Пароль" required>
                        <button type="submit" class="btn btn-primary w-100">Войти</button>
                    </form>
                    <p class="mt-2 text-muted text-center"><small>admin/admin или student/student</small></p>
                </div>
            </div>
        </div>
    </div>
    """
    return render_template_string(BASE_HTML + form)

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session: return redirect(url_for('login'))
    db = get_db()
    subjects = db.execute('SELECT * FROM subjects').fetchall()
    
    # Если админ, добавляем форму для создания предмета
    admin_form = ""
    if session['role'] == 'admin':
        admin_form = """
        <div class="card mt-4">
            <div class="card-body">
                <h5>Добавить предмет (Админ)</h5>
                <form method="POST" action="/add_subject" class="d-flex">
                    <input type="text" name="name" class="form-control me-2" placeholder="Название предмета" required>
                    <button type="submit" class="btn btn-success">Добавить</button>
                </form>
            </div>
        </div>
        """

    content = f"""
    <h2>Меню выбора предмета</h2>
    <div class="row mt-3">
        {{% for subject in subjects %}}
            <div class="col-md-4 mb-3">
                <div class="card shadow-sm">
                    <div class="card-body">
                        <h5 class="card-title">{{{{ subject['name'] }}}}</h5>
                        <a href="/subject/{{{{ subject['id'] }}}}" class="btn btn-outline-primary">Перейти</a>
                    </div>
                </div>
            </div>
        {{% endfor %}}
    </div>
    {admin_form}
    """
    return render_template_string(BASE_HTML + content)

@app.route('/add_subject', methods=['POST'])
def add_subject():
    if session.get('role') != 'admin': return redirect(url_for('dashboard'))
    name = request.form['name']
    db = get_db()
    db.execute('INSERT INTO subjects (name) VALUES (?)', (name,))
    db.commit()
    return redirect(url_for('dashboard'))

@app.route('/subject/<int:subject_id>')
def subject(subject_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    db = get_db()
    subject = db.execute('SELECT * FROM subjects WHERE id = ?', (subject_id,)).fetchone()
    tasks = db.execute('SELECT * FROM tasks WHERE subject_id = ?', (subject_id,)).fetchall()

    admin_form = ""
    if session['role'] == 'admin':
        admin_form = f"""
        <div class="card mt-4">
            <div class="card-body">
                <h5>Добавить задание (Админ)</h5>
                <form method="POST" action="/add_task/{subject_id}" enctype="multipart/form-data">
                    <input type="text" name="title" class="form-control mb-2" placeholder="Название задачи" required>
                    <textarea name="description" class="form-control mb-2" placeholder="Описание"></textarea>
                    <input type="file" name="admin_file" class="form-control mb-2">
                    <button type="submit" class="btn btn-success">Создать задачу</button>
                </form>
            </div>
        </div>
        """

    content = f"""
    <h2>Предмет: {subject['name']}</h2>
    <a href="/dashboard" class="btn btn-secondary mb-3">Назад к предметам</a>
    
    <div class="list-group">
        {{% for task in tasks %}}
            <a href="/task/{{{{ task['id'] }}}}" class="list-group-item list-group-item-action d-flex justify-content-between align-items-center">
                {{{{ task['title'] }}}}
                <span class="badge bg-primary rounded-pill">Открыть</span>
            </a>
        {{% endfor %}}
    </div>
    {admin_form}
    """
    return render_template_string(BASE_HTML + content)

@app.route('/add_task/<int:subject_id>', methods=['POST'])
def add_task(subject_id):
    if session.get('role') != 'admin': return redirect(url_for('login'))
    title = request.form['title']
    description = request.form['description']
    file_path = None
    
    if 'admin_file' in request.files:
        file = request.files['admin_file']
        if file.filename != '':
            filename = secure_filename(file.filename)
            file_path = filename
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            
    db = get_db()
    db.execute('INSERT INTO tasks (subject_id, title, description, admin_file) VALUES (?, ?, ?, ?)', 
               (subject_id, title, description, file_path))
    db.commit()
    return redirect(url_for('subject', subject_id=subject_id))

@app.route('/task/<int:task_id>', methods=['GET', 'POST'])
def task(task_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    db = get_db()
    task = db.execute('SELECT * FROM tasks WHERE id = ?', (task_id,)).fetchone()
    
    if request.method == 'POST':
        if 'file' in request.files:
            file = request.files['file']
            if file.filename != '':
                filename = secure_filename(file.filename)
                # Добавляем время к имени файла, чтобы не перезаписывались
                time_str = datetime.now().strftime("%Y%m%d_%H%M%S")
                unique_filename = f"{session['username']}_{time_str}_{filename}"
                file.save(os.path.join(app.config['UPLOAD_FOLDER'], unique_filename))
                
                now = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
                db.execute('INSERT INTO submissions (task_id, user_id, file_path, timestamp) VALUES (?, ?, ?, ?)', 
                           (task_id, session['user_id'], unique_filename, now))
                db.commit()
                return redirect(url_for('task', task_id=task_id))

    # Получаем работы студентов (для админа) или свои (для студента)
    if session['role'] == 'admin':
        submissions = db.execute('''
            SELECT s.*, u.username FROM submissions s 
            JOIN users u ON s.user_id = u.id 
            WHERE s.task_id = ? ORDER BY s.timestamp DESC
        ''', (task_id,)).fetchall()
    else:
        submissions = db.execute('''
            SELECT * FROM submissions WHERE task_id = ? AND user_id = ? ORDER BY timestamp DESC
        ''', (task_id, session['user_id'])).fetchall()

    admin_file_html = ""
    if task['admin_file']:
        admin_file_html = f"<p><strong>Файл от преподавателя:</strong> <a href='/download/{task['admin_file']}'>Скачать</a></p>"

    # Студент может загружать файлы, админ нет
    upload_form = ""
    if session['role'] == 'user':
        upload_form = """
        <div class="card mt-4">
            <div class="card-body">
                <h5>Загрузить ответ</h5>
                <form method="POST" enctype="multipart/form-data">
                    <input type="file" name="file" class="form-control mb-2" required>
                    <button type="submit" class="btn btn-primary">Отправить работу</button>
                </form>
            </div>
        </div>
        """

    subs_html = ""
    for s in submissions:
        author = f"<strong>{s['username']}</strong> | " if session['role'] == 'admin' else ""
        delete_btn = ""
        # Удалять может либо сам студент, либо админ
        if session['role'] == 'admin' or s['user_id'] == session['user_id']:
            delete_btn = f"<a href='/delete_submission/{s['id']}' class='btn btn-sm btn-danger ms-2'>Удалить</a>"
            
        subs_html += f"""
        <li class="list-group-item d-flex justify-content-between align-items-center">
            <div>
                {author} Загружено: {s['timestamp']} 
                <a href="/download/{s['file_path']}" class="ms-2">Скачать файл</a>
            </div>
            {delete_btn}
        </li>
        """

    content = f"""
    <a href="/subject/{task['subject_id']}" class="btn btn-secondary mb-3">Назад к задачам</a>
    <div class="card mb-4">
        <div class="card-body">
            <h3>{task['title']}</h3>
            <p>{task['description']}</p>
            {admin_file_html}
        </div>
    </div>
    
    <h4>Работы пользователей:</h4>
    <ul class="list-group mb-4">
        {subs_html if subs_html else "<li class='list-group-item text-muted'>Пока нет работ</li>"}
    </ul>
    
    {upload_form}
    """
    return render_template_string(BASE_HTML + content)

@app.route('/download/<filename>')
def download_file(filename):
    if 'user_id' not in session: return redirect(url_for('login'))
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename, as_attachment=True)

@app.route('/delete_submission/<int:sub_id>')
def delete_submission(sub_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    db = get_db()
    sub = db.execute('SELECT * FROM submissions WHERE id = ?', (sub_id,)).fetchone()
    
    # Проверка прав: админ или владелец файла
    if sub and (session['role'] == 'admin' or sub['user_id'] == session['user_id']):
        # Удаляем файл с диска
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], sub['file_path'])
        if os.path.exists(filepath):
            os.remove(filepath)
        # Удаляем из базы
        db.execute('DELETE FROM submissions WHERE id = ?', (sub_id,))
        db.commit()
        return redirect(url_for('task', task_id=sub['task_id']))
    return "Нет прав"

if __name__ == '__main__':
    app.run(debug=True)