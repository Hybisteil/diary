import os, sqlite3, uuid, html
from datetime import datetime
from functools import wraps
from flask import Flask, render_template_string, request, redirect, url_for, session, send_from_directory, flash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'database.db')
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

app = Flask(__name__)
app.secret_key = 'supersecretkey'
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024

HEAD_HTML = """
<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Учебный диск</title>
<link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
<script>
function onFileChange(input) {
  const span = document.getElementById(input.dataset.label);
  if (span) span.textContent = input.files.length ? input.files[0].name : 'Файл не выбран';
}
</script>
</head>
<body class="bg-light">
<nav class="navbar navbar-dark bg-dark mb-4">
  <div class="container flex-wrap gap-2">
    <span class="navbar-brand mb-0">Учебный диск</span>
    {% if session.user_id %}
    <div class="text-white d-flex align-items-center gap-2 flex-wrap">
      {% if session.role == 'admin' %}
      <a href="{{ url_for('dashboard') }}" class="btn btn-sm btn-outline-light">Папки</a>
      <a href="{{ url_for('groups_page') }}" class="btn btn-sm btn-outline-warning">Группы</a>
      <form method="POST" action="{{ url_for('set_admin_group') }}" class="d-flex align-items-center">
        <select name="group_id" class="form-select form-select-sm" onchange="this.form.submit()" style="width:auto">
          <option value="0" {% if not session.admin_group_id %}selected{% endif %}>Все группы</option>
          {% for g in nav_groups %}
            <option value="{{ g.id }}" {% if session.admin_group_id == g.id %}selected{% endif %}>{{ g.name }}</option>
          {% endfor %}
        </select>
      </form>
      <a href="{{ url_for('logs') }}" class="btn btn-sm btn-outline-info">Журнал</a>
      {% else %}
      <a href="{{ url_for('dashboard') }}" class="btn btn-sm btn-outline-light">Папки</a>
      {% endif %}
      <span class="small ms-2">{{ session.full_name }}</span>
      <a href="{{ url_for('logout') }}" class="btn btn-sm btn-outline-light">Выйти</a>
    </div>
    {% endif %}
  </div>
</nav>
<div class="container pb-5">
{% with messages = get_flashed_messages() %}
  {% for m in messages %}<div class="alert alert-info">{{ m }}</div>{% endfor %}
{% endwith %}
"""

FOOT_HTML = """
</div>
</body>
</html>
"""

def render_page(body, **ctx):
    with get_db() as conn:
        ctx.setdefault('nav_groups', conn.execute('SELECT * FROM groups ORDER BY name').fetchall())
    return render_template_string(HEAD_HTML + body + FOOT_HTML, **ctx)

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def now_str():
    return datetime.now().strftime('%d.%m.%Y %H:%M:%S')

def log_event(level, source, message):
    with get_db() as conn:
        conn.execute('INSERT INTO logs (time, level, source, message) VALUES (?,?,?,?)',
                     (now_str(), level, source, message))
        conn.commit()

def init_db():
    with get_db() as conn:
        conn.executescript('''
        CREATE TABLE IF NOT EXISTS groups (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE,
            password TEXT,
            role TEXT,
            group_id INTEGER,
            full_name TEXT
        );
        CREATE TABLE IF NOT EXISTS subjects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject_id INTEGER,
            title TEXT,
            description TEXT,
            created_at TEXT,
            admin_file TEXT,
            admin_original TEXT,
            group_ids TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER,
            user_id INTEGER,
            group_id INTEGER,
            filename TEXT,
            original_name TEXT,
            timestamp TEXT,
            status TEXT DEFAULT 'Проверяется',
            teacher_reply TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            time TEXT,
            level TEXT,
            source TEXT,
            message TEXT
        );
        ''')
        if not conn.execute('SELECT * FROM users WHERE username=?', ('admin',)).fetchone():
            conn.execute('INSERT INTO users (username, password, role, full_name) VALUES (?,?,?,?)',
                         ('admin', 'admin', 'admin', 'Администратор'))
        conn.commit()

init_db()

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if session.get('role') != 'admin':
            flash('Доступ запрещён')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated

def task_allowed_groups(task):
    gids = (task['group_ids'] or '').strip()
    if not gids:
        return None
    return [int(x) for x in gids.split(',') if x.strip().isdigit()]

def task_visible_to_student(task, group_id):
    allowed = task_allowed_groups(task)
    if allowed is None:
        return True
    return group_id in allowed

def delete_task_everything(task_id, conn):
    task = conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
    if task and task['admin_file']:
        p = os.path.join(app.config['UPLOAD_FOLDER'], task['admin_file'])
        if os.path.exists(p):
            os.remove(p)
    subs = conn.execute('SELECT * FROM submissions WHERE task_id=?', (task_id,)).fetchall()
    for s in subs:
        p = os.path.join(app.config['UPLOAD_FOLDER'], s['filename'])
        if os.path.exists(p):
            os.remove(p)
    conn.execute('DELETE FROM submissions WHERE task_id=?', (task_id,))
    conn.execute('DELETE FROM tasks WHERE id=?', (task_id,))

@app.route('/', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        u = request.form['username'].strip()
        p = request.form['password'].strip()
        with get_db() as conn:
            user = conn.execute('SELECT * FROM users WHERE username=? AND password=?', (u,p)).fetchone()
        if user:
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['role'] = user['role']
            session['full_name'] = user['full_name'] or user['username']
            session['group_id'] = user['group_id']
            session.pop('admin_group_id', None)
            log_event('INFO', 'Auth', f'Вход пользователя {u}')
            return redirect(url_for('dashboard'))
        log_event('ERROR', 'Auth', f'Неудачная попытка входа: {u}')
        flash('Неверный логин или пароль')

    body = """
    <div class="row justify-content-center mt-5">
      <div class="col-md-4">
        <div class="card p-4 shadow-sm">
          <h4 class="text-center mb-3">Вход</h4>
          <form method="POST">
            <input name="username" class="form-control mb-2" placeholder="Логин" required>
            <input name="password" type="password" class="form-control mb-3" placeholder="Пароль" required>
            <button class="btn btn-primary w-100">Войти</button>
          </form>
          <div class="mt-3 text-center">
            <a href="{{ url_for('register') }}" class="small">Регистрация</a>
          </div>
        </div>
      </div>
    </div>
    """
    return render_page(body)

@app.route('/register', methods=['GET','POST'])
def register():
    with get_db() as conn:
        groups = conn.execute('SELECT * FROM groups ORDER BY name').fetchall()
    if request.method == 'POST':
        u = request.form['username'].strip()
        p = request.form['password'].strip()
        fn = request.form['full_name'].strip()
        gid = request.form.get('group_id')
        if not groups:
            flash('Нет групп')
        elif not u or not p or not fn or not gid:
            flash('Заполните все поля')
        else:
            with get_db() as conn:
                try:
                    conn.execute('INSERT INTO users (username,password,role,group_id,full_name) VALUES (?,?,?,?,?)',
                                 (u,p,'user',int(gid),fn))
                    conn.commit()
                    log_event('INFO', 'Auth', f'Зарегистрирован студент {u}')
                    return redirect(url_for('login'))
                except sqlite3.IntegrityError:
                    flash('Логин занят')
    body = """
    <div class="row justify-content-center mt-4">
      <div class="col-md-5">
        <div class="card p-4 shadow-sm">
          <h4>Регистрация</h4>
          {% if groups %}
          <form method="POST">
            <input name="username" class="form-control mb-2" placeholder="Логин" required>
            <input name="password" type="password" class="form-control mb-2" placeholder="Пароль" required>
            <input name="full_name" class="form-control mb-2" placeholder="ФИО" required>
            <select name="group_id" class="form-select mb-3" required>
              <option value="">Группа</option>
              {% for g in groups %}
              <option value="{{ g.id }}">{{ g.name }}</option>
              {% endfor %}
            </select>
            <button class="btn btn-success w-100">Зарегистрироваться</button>
          </form>
          {% else %}
            <div class="alert alert-warning">Сначала создайте группу</div>
          {% endif %}
          <div class="mt-3"><a href="{{ url_for('login') }}">Назад</a></div>
        </div>
      </div>
    </div>
    """
    return render_page(body, groups=groups)

@app.route('/logout')
def logout():
    if 'user_id' in session:
        log_event('INFO', 'Auth', f"Выход {session.get('username')}")
    session.clear()
    return redirect(url_for('login'))

@app.route('/set_admin_group', methods=['POST'])
@admin_required
def set_admin_group():
    gid = int(request.form.get('group_id', 0))
    if gid > 0:
        session['admin_group_id'] = gid
    else:
        session.pop('admin_group_id', None)
    return redirect(request.referrer or url_for('dashboard'))

@app.route('/groups')
@admin_required
def groups_page():
    with get_db() as conn:
        groups = conn.execute('SELECT * FROM groups ORDER BY name').fetchall()
        students = conn.execute('''
            SELECT u.*, g.name AS group_name
            FROM users u LEFT JOIN groups g ON u.group_id = g.id
            WHERE u.role='user' ORDER BY g.name, u.full_name
        ''').fetchall()
    body = """
    <div class="d-flex justify-content-between align-items-center mb-3">
      <h3>Группы</h3>
      <a href="{{ url_for('dashboard') }}" class="btn btn-secondary btn-sm">← К предметам</a>
    </div>
    <div class="card p-3 mb-4">
      <form method="POST" action="{{ url_for('add_group') }}" class="d-flex gap-2">
        <input name="name" class="form-control" placeholder="Название группы" required>
        <button class="btn btn-primary">Создать</button>
      </form>
    </div>
    <div class="row g-3 mb-4">
      {% for g in groups %}
      <div class="col-md-4">
        <div class="card p-3 shadow-sm d-flex flex-row justify-content-between align-items-center">
          <span>{{ g.name }}</span>
          <a href="{{ url_for('delete_group', group_id=g.id) }}" class="btn btn-sm btn-outline-danger"
             onclick="return confirm('Удалить?')">Удалить</a>
        </div>
      </div>
      {% else %}
      <p class="text-muted">Нет групп</p>
      {% endfor %}
    </div>
    <h5>Студенты</h5>
    <table class="table table-bordered bg-white">
      <thead class="table-dark"><tr><th>ФИО</th><th>Логин</th><th>Группа</th></tr></thead>
      <tbody>
      {% for s in students %}
        <tr><td>{{ s.full_name }}</td><td>{{ s.username }}</td><td>{{ s.group_name or '—' }}</td></tr>
      {% else %}
        <tr><td colspan="3">—</td></tr>
      {% endfor %}
      </tbody>
    </table>
    """
    return render_page(body, groups=groups, students=students)

@app.route('/add_group', methods=['POST'])
@admin_required
def add_group():
    name = request.form['name'].strip()
    if name:
        with get_db() as conn:
            try:
                conn.execute('INSERT INTO groups (name) VALUES (?)', (name,))
                conn.commit()
                log_event('INFO', 'Groups', f'Создана группа {name}')
            except sqlite3.IntegrityError:
                flash('Группа уже есть')
    return redirect(url_for('groups_page'))

@app.route('/delete_group/<int:group_id>')
@admin_required
def delete_group(group_id):
    with get_db() as conn:
        conn.execute('DELETE FROM groups WHERE id=?', (group_id,))
        conn.commit()
    if session.get('admin_group_id') == group_id:
        session.pop('admin_group_id', None)
    log_event('WARNING', 'Groups', f'Удалена группа ID={group_id}')
    return redirect(url_for('groups_page'))

@app.route('/dashboard')
@login_required
def dashboard():
    with get_db() as conn:
        subjects = conn.execute('SELECT * FROM subjects ORDER BY id DESC').fetchall()
    admin_controls = ''
    if session['role'] == 'admin':
        admin_controls = """
        <div class="card p-3 mb-4">
          <form method="POST" action="{{ url_for('add_subject') }}" class="d-flex gap-2">
            <input name="name" class="form-control" placeholder="Название предмета" required>
            <button class="btn btn-success">Создать папку</button>
          </form>
        </div>
        """
    body = admin_controls + """
    <h3>Предметы</h3>
    <div class="row g-3">
    {% for s in subjects %}
      <div class="col-md-4">
        <div class="card p-3 h-100 shadow-sm">
          <h5>{{ s.name }}</h5>
          <small class="text-muted">{{ s.created_at }}</small>
          <div class="mt-3 d-flex gap-2">
            <a href="{{ url_for('subject', subject_id=s.id) }}" class="btn btn-primary btn-sm">Открыть</a>
            {% if session.role == 'admin' %}
            <a href="{{ url_for('delete_subject', subject_id=s.id) }}" class="btn btn-danger btn-sm"
               onclick="return confirm('Удалить?')">Удалить</a>
            {% endif %}
          </div>
        </div>
      </div>
    {% else %}
      <p class="text-muted">Нет предметов</p>
    {% endfor %}
    </div>
    """
    return render_page(body, subjects=subjects)

@app.route('/add_subject', methods=['POST'])
@admin_required
def add_subject():
    name = request.form['name'].strip()
    if name:
        with get_db() as conn:
            conn.execute('INSERT INTO subjects (name, created_at) VALUES (?,?)', (name, now_str()))
            conn.commit()
        log_event('INFO', 'Subjects', f'Создан предмет {name}')
    return redirect(url_for('dashboard'))

@app.route('/delete_subject/<int:subject_id>')
@admin_required
def delete_subject(subject_id):
    with get_db() as conn:
        tasks = conn.execute('SELECT id FROM tasks WHERE subject_id=?', (subject_id,)).fetchall()
        for t in tasks:
            delete_task_everything(t['id'], conn)
        conn.execute('DELETE FROM subjects WHERE id=?', (subject_id,))
        conn.commit()
    log_event('WARNING', 'Subjects', f'Удален предмет ID={subject_id}')
    return redirect(url_for('dashboard'))

@app.route('/subject/<int:subject_id>')
@login_required
def subject(subject_id):
    with get_db() as conn:
        subj = conn.execute('SELECT * FROM subjects WHERE id=?', (subject_id,)).fetchone()
        if not subj:
            return redirect(url_for('dashboard'))
        all_tasks = conn.execute('SELECT * FROM tasks WHERE subject_id=? ORDER BY id DESC', (subject_id,)).fetchall()
        groups = conn.execute('SELECT * FROM groups ORDER BY name').fetchall()

    if session['role'] == 'admin':
        tasks = all_tasks
        if session.get('admin_group_id'):
            tasks = [t for t in tasks if task_visible_to_student(t, session['admin_group_id'])]
    else:
        tasks = [t for t in all_tasks if task_visible_to_student(t, session.get('group_id'))]

    admin_form = ''
    if session['role'] == 'admin':
        group_checks = ''.join(
            f'<div class="form-check form-check-inline"><input class="form-check-input" type="checkbox" name="group_ids" value="{g.id}" id="g{g.id}"><label class="form-check-label" for="g{g.id}">{g.name}</label></div>'
            for g in groups
        )
        admin_form = f"""
        <div class="card p-3 mb-4">
          <h5>Добавить задание</h5>
          <form method="POST" action="{{{{ url_for('add_task', subject_id=subject_id) }}}}" enctype="multipart/form-data">
            <input name="title" class="form-control mb-2" placeholder="Название" required>
            <textarea name="description" class="form-control mb-2" placeholder="Описание"></textarea>
            <div class="mb-2">
              <div class="form-check form-check-inline">
                <input class="form-check-input" type="checkbox" name="all_groups" value="1" id="allg" checked>
                <label class="form-check-label" for="allg">Все группы</label>
              </div>
              {group_checks}
            </div>
            <div class="input-group mb-2">
              <input type="file" name="admin_file" id="taskFile" class="d-none" data-label="taskFileLabel" onchange="onFileChange(this)">
              <label class="btn btn-outline-secondary" for="taskFile">Выбрать файл</label>
              <span class="form-control" id="taskFileLabel">Файл не выбран</span>
            </div>
            <button class="btn btn-success">Создать</button>
          </form>
        </div>
        """

    body = """
    <a href="{{ url_for('dashboard') }}" class="btn btn-secondary btn-sm mb-3">← К предметам</a>
    <h3>{{ subj.name }}</h3>
    """ + admin_form + """
    <div class="list-group">
    {% for t in tasks %}
      <div class="list-group-item d-flex justify-content-between align-items-center flex-wrap gap-2">
        <div>
          <h5 class="mb-1">{{ t.title }}</h5>
          <small class="text-muted">{{ t.created_at }}</small>
        </div>
        <div class="d-flex gap-2">
          <a href="{{ url_for('task', task_id=t.id) }}" class="btn btn-primary btn-sm">Открыть</a>
          {% if session.role == 'admin' %}
          <a href="{{ url_for('edit_task', task_id=t.id) }}" class="btn btn-warning btn-sm">Редактировать</a>
          <a href="{{ url_for('delete_task', task_id=t.id) }}" class="btn btn-danger btn-sm"
             onclick="return confirm('Удалить?')">Удалить</a>
          {% endif %}
        </div>
      </div>
    {% else %}
      <p class="text-muted">Нет заданий</p>
    {% endfor %}
    </div>
    """
    return render_page(body, subj=subj, tasks=tasks, groups=groups, subject_id=subject_id)

@app.route('/add_task/<int:subject_id>', methods=['POST'])
@admin_required
def add_task(subject_id):
    title = request.form['title'].strip()
    desc = request.form.get('description', '').strip()
    all_groups = request.form.get('all_groups')
    gids = request.form.getlist('group_ids')
    group_ids_str = '' if all_groups or not gids else ','.join(gids)

    admin_file = request.files.get('admin_file')
    filename = None
    original = None
    if admin_file and admin_file.filename:
        original = admin_file.filename
        ext = os.path.splitext(original)[1]
        filename = f"task_{uuid.uuid4().hex}{ext}"
        admin_file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))

    with get_db() as conn:
        conn.execute('INSERT INTO tasks (subject_id, title, description, created_at, admin_file, admin_original, group_ids) VALUES (?,?,?,?,?,?,?)',
                     (subject_id, title, desc, now_str(), filename, original, group_ids_str))
        conn.commit()
    log_event('INFO', 'Tasks', f'Создано задание {title}')
    return redirect(url_for('subject', subject_id=subject_id))

@app.route('/task/<int:task_id>/edit', methods=['GET','POST'])
@admin_required
def edit_task(task_id):
    with get_db() as conn:
        task = conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not task:
            return redirect(url_for('dashboard'))
        groups = conn.execute('SELECT * FROM groups ORDER BY name').fetchall()
        if request.method == 'POST':
            title = request.form['title'].strip()
            desc = request.form.get('description', '').strip()
            all_groups = request.form.get('all_groups')
            gids = request.form.getlist('group_ids')
            group_ids_str = '' if all_groups or not gids else ','.join(gids)

            admin_file = request.files.get('admin_file')
            filename = task['admin_file']
            original = task['admin_original']

            if request.form.get('remove_admin_file') and filename:
                p = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                if os.path.exists(p):
                    os.remove(p)
                filename = None
                original = None

            if admin_file and admin_file.filename:
                if filename:
                    oldp = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                    if os.path.exists(oldp):
                        os.remove(oldp)
                original = admin_file.filename
                ext = os.path.splitext(original)[1]
                filename = f"task_{uuid.uuid4().hex}{ext}"
                admin_file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))

            conn.execute('UPDATE tasks SET title=?, description=?, admin_file=?, admin_original=?, group_ids=? WHERE id=?',
                         (title, desc, filename, original, group_ids_str, task_id))
            conn.commit()
            log_event('INFO', 'Tasks', f'Изменено задание ID={task_id}')
            return redirect(url_for('task', task_id=task_id))

    selected_gids = [x for x in (task['group_ids'] or '').split(',') if x]
    body = """
    <a href="{{ url_for('task', task_id=task.id) }}" class="btn btn-secondary btn-sm mb-3">← Назад</a>
    <div class="card p-4">
      <h4>Редактировать задание</h4>
      <form method="POST" enctype="multipart/form-data">
        <input name="title" class="form-control mb-2" value="{{ task.title }}" required>
        <textarea name="description" class="form-control mb-3">{{ task.description or '' }}</textarea>

        <div class="mb-3">
          <div class="form-check form-check-inline">
            <input class="form-check-input" type="checkbox" name="all_groups" value="1" id="allg" {% if not task.group_ids %}checked{% endif %}>
            <label class="form-check-label" for="allg">Все группы</label>
          </div>
          {% for g in groups %}
          <div class="form-check form-check-inline">
            <input class="form-check-input" type="checkbox" name="group_ids" value="{{ g.id }}" id="g{{ g.id }}"
                   {% if g.id|string in selected_gids %}checked{% endif %}>
            <label class="form-check-label" for="g{{ g.id }}">{{ g.name }}</label>
          </div>
          {% endfor %}
        </div>

        {% if task.admin_file %}
        <div class="mb-2">
          Файл: <a href="{{ url_for('download_task_file', task_id=task.id) }}">{{ task.admin_original }}</a>
          <label class="ms-2"><input type="checkbox" name="remove_admin_file" value="1"> Удалить файл</label>
        </div>
        {% endif %}

        <div class="input-group mb-3">
          <input type="file" name="admin_file" id="editTaskFile" class="d-none" data-label="editTaskFileLabel" onchange="onFileChange(this)">
          <label class="btn btn-outline-secondary" for="editTaskFile">Выбрать файл</label>
          <span class="form-control" id="editTaskFileLabel">Файл не выбран</span>
        </div>

        <button class="btn btn-primary">Сохранить</button>
      </form>
    </div>
    """
    return render_page(body, task=task, groups=groups, selected_gids=selected_gids)

@app.route('/delete_task/<int:task_id>')
@admin_required
def delete_task(task_id):
    with get_db() as conn:
        task = conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if task:
            sid = task['subject_id']
            delete_task_everything(task_id, conn)
            conn.commit()
            log_event('WARNING', 'Tasks', f'Удалено задание ID={task_id}')
            return redirect(url_for('subject', subject_id=sid))
    return redirect(url_for('dashboard'))

@app.route('/download/task/<int:task_id>')
@login_required
def download_task_file(task_id):
    with get_db() as conn:
        task = conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
    if not task or not task['admin_file']:
        return redirect(url_for('dashboard'))
    return send_from_directory(app.config['UPLOAD_FOLDER'], task['admin_file'],
                               as_attachment=True, download_name=task['admin_original'])

@app.route('/download/submission/<int:sub_id>')
@login_required
def download_submission_file(sub_id):
    with get_db() as conn:
        sub = conn.execute('SELECT * FROM submissions WHERE id=?', (sub_id,)).fetchone()
    if not sub:
        return redirect(url_for('dashboard'))
    if session['role'] != 'admin' and sub['user_id'] != session['user_id']:
        return redirect(url_for('dashboard'))
    return send_from_directory(app.config['UPLOAD_FOLDER'], sub['filename'],
                               as_attachment=True, download_name=sub['original_name'])

@app.route('/task/<int:task_id>', methods=['GET','POST'])
@login_required
def task(task_id):
    with get_db() as conn:
        task = conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not task:
            return redirect(url_for('dashboard'))

        if session['role'] == 'user' and not task_visible_to_student(task, session.get('group_id')):
            return redirect(url_for('dashboard'))

        groups = conn.execute('SELECT * FROM groups ORDER BY name').fetchall()

        if request.method == 'POST':
            if session['role'] != 'user':
                return redirect(url_for('task', task_id=task_id))
            file = request.files.get('answer_file')
            if file and file.filename:
                original = file.filename
                ext = os.path.splitext(original)[1]
                filename = f"sub_{uuid.uuid4().hex}{ext}"
                file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                conn.execute('''INSERT INTO submissions
                    (task_id, user_id, group_id, filename, original_name, timestamp, status, teacher_reply)
                    VALUES (?,?,?,?,?,?,?,?)''',
                    (task_id, session['user_id'], session.get('group_id'), filename, original, now_str(), 'Проверяется', ''))
                conn.commit()
                log_event('INFO', 'Upload', f"{session['username']} загрузил {original}")
            return redirect(url_for('task', task_id=task_id))

        selected_group = request.args.get('group', type=int)
        if session['role'] == 'admin' and not selected_group:
            selected_group = session.get('admin_group_id')

        subs = []
        group_students = []
        if session['role'] == 'admin':
            if selected_group:
                group_students = conn.execute(
                    "SELECT * FROM users WHERE role='user' AND group_id=? ORDER BY full_name", (selected_group,)
                ).fetchall()
                subs = conn.execute('''
                    SELECT s.*, u.username, u.full_name, g.name as group_name
                    FROM submissions s
                    JOIN users u ON s.user_id = u.id
                    LEFT JOIN groups g ON s.group_id = g.id
                    WHERE s.task_id=? AND s.group_id=?
                    ORDER BY s.timestamp DESC
                ''', (task_id, selected_group)).fetchall()
            else:
                subs = conn.execute('''
                    SELECT s.*, u.username, u.full_name, g.name as group_name
                    FROM submissions s
                    JOIN users u ON s.user_id = u.id
                    LEFT JOIN groups g ON s.group_id = g.id
                    WHERE s.task_id=?
                    ORDER BY s.timestamp DESC
                ''', (task_id,)).fetchall()
        else:
            subs = conn.execute(
                'SELECT * FROM submissions WHERE task_id=? AND user_id=? ORDER BY timestamp DESC',
                (task_id, session['user_id'])
            ).fetchall()

    body = """
    <a href="{{ url_for('subject', subject_id=subject_id) }}" class="btn btn-secondary btn-sm mb-3">← Назад</a>
    <div class="card p-3 mb-4 shadow-sm">
      <div class="d-flex justify-content-between align-items-start flex-wrap gap-2">
        <div>
          <h4>{{ task.title }}</h4>
          <p class="mb-2">{{ task.description }}</p>
          <div>
            {% if task.admin_file %}
              <a href="{{ url_for('download_task_file', task_id=task.id) }}" class="btn btn-sm btn-outline-primary">
                {{ task.admin_original }}
              </a>
            {% endif %}
          </div>
          <small class="text-muted">{{ task.created_at }}</small>
        </div>
        {% if session.role == 'admin' %}
        <div>
          <a href="{{ url_for('edit_task', task_id=task.id) }}" class="btn btn-warning btn-sm">Редактировать</a>
        </div>
        {% endif %}
      </div>
    </div>
    """

    if session['role'] == 'admin':
        body += """
        <form method="GET" class="mb-3 d-flex align-items-center gap-2">
          <span>Группа:</span>
          <select name="group" class="form-select w-auto" onchange="this.form.submit()">
            <option value="">Все</option>
            {% for g in groups %}
            <option value="{{ g.id }}" {% if selected_group == g.id %}selected{% endif %}>{{ g.name }}</option>
            {% endfor %}
          </select>
        </form>
        """

        if selected_group and group_students:
            for st in group_students:
                st_subs = [s for s in subs if s['user_id'] == st['id']]
                body += f'<div class="card p-3 mb-2 shadow-sm"><div class="fw-bold">{html.escape(st["full_name"] or st["username"])}</div>'
                if not st_subs:
                    body += '<div class="small text-muted mt-1">Не сдано</div>'
                for s in st_subs:
                    status_class = 'bg-success' if s['status']=='Принято' else ('bg-warning text-dark' if s['status']=='На доработке' else 'bg-secondary')
                    body += f"""
                    <div class="mt-2 pt-2 border-top">
                      <div class="small text-muted">{s['timestamp']}</div>
                      <div><a href="{url_for('download_submission_file', sub_id=s['id'])}">{html.escape(s['original_name'])}</a></div>
                      <div><span class="badge {status_class}">{s['status']}</span></div>
                      <form method="POST" action="{url_for('reply', sub_id=s['id'])}" class="mt-2 d-flex gap-2 flex-wrap">
                        <select name="status" class="form-select form-select-sm w-auto">
                          <option {'selected' if s['status']=='Проверяется' else ''}>Проверяется</option>
                          <option {'selected' if s['status']=='Принято' else ''}>Принято</option>
                          <option {'selected' if s['status']=='На доработке' else ''}>На доработке</option>
                        </select>
                        <input name="reply" class="form-control form-control-sm flex-grow-1" value="{html.escape(s['teacher_reply'] or '')}" placeholder="Комментарий">
                        <button class="btn btn-sm btn-primary">Сохранить</button>
                        <a href="{url_for('delete_submission', sub_id=s['id'])}" class="btn btn-sm btn-outline-danger" onclick="return confirm('Удалить?')">Удалить</a>
                      </form>
                    </div>
                    """
                body += '</div>'
        else:
            for s in subs:
                status_class = 'bg-success' if s['status']=='Принято' else ('bg-warning text-dark' if s['status']=='На доработке' else 'bg-secondary')
                body += f"""
                <div class="card p-3 mb-2 shadow-sm">
                  <div class="d-flex justify-content-between flex-wrap gap-2">
                    <div>
                      <b>{html.escape(s['full_name'] or s['username'])}</b> ({html.escape(s['group_name'] or '—')})
                      <div class="small text-muted">{s['timestamp']}</div>
                      <div><a href="{url_for('download_submission_file', sub_id=s['id'])}">{html.escape(s['original_name'])}</a></div>
                      <div><span class="badge {status_class}">{s['status']}</span></div>
                    </div>
                    <div>
                      <a href="{url_for('delete_submission', sub_id=s['id'])}" class="btn btn-sm btn-outline-danger" onclick="return confirm('Удалить?')">Удалить</a>
                    </div>
                  </div>
                  <form method="POST" action="{url_for('reply', sub_id=s['id'])}" class="mt-2 d-flex gap-2 flex-wrap">
                    <select name="status" class="form-select form-select-sm w-auto">
                      <option {'selected' if s['status']=='Проверяется' else ''}>Проверяется</option>
                      <option {'selected' if s['status']=='Принято' else ''}>Принято</option>
                      <option {'selected' if s['status']=='На доработке' else ''}>На доработке</option>
                    </select>
                    <input name="reply" class="form-control form-control-sm flex-grow-1" value="{html.escape(s['teacher_reply'] or '')}" placeholder="Комментарий">
                    <button class="btn btn-sm btn-primary">Сохранить</button>
                  </form>
                </div>
                """
    else:
        for s in subs:
            status_class = 'bg-success' if s['status']=='Принято' else ('bg-warning text-dark' if s['status']=='На доработке' else 'bg-secondary')
            body += f"""
            <div class="card p-3 mb-2 shadow-sm">
              <div><a href="{url_for('download_submission_file', sub_id=s['id'])}">{html.escape(s['original_name'])}</a></div>
              <div class="small text-muted">{s['timestamp']}</div>
              <div><span class="badge {status_class}">{s['status']}</span></div>
              {f'<div class="mt-1">{html.escape(s["teacher_reply"])}</div>' if s['teacher_reply'] else ''}
              <div class="mt-2">
                <a href="{url_for('delete_submission', sub_id=s['id'])}" class="btn btn-sm btn-outline-danger" onclick="return confirm('Удалить?')">Удалить</a>
              </div>
            </div>
            """
        body += """
        <div class="card p-3 mt-3 shadow-sm">
          <form method="POST" enctype="multipart/form-data">
            <div class="input-group mb-2">
              <input type="file" name="answer_file" id="answerFile" class="d-none" data-label="answerFileLabel" onchange="onFileChange(this)" required>
              <label class="btn btn-outline-secondary" for="answerFile">Выбрать файл</label>
              <span class="form-control" id="answerFileLabel">Файл не выбран</span>
            </div>
            <button class="btn btn-primary">Отправить</button>
          </form>
        </div>
        """

    return render_page(body, task=task, groups=groups, selected_group=selected_group,
                       subs=subs, group_students=group_students, subject_id=task['subject_id'])

@app.route('/reply/<int:sub_id>', methods=['POST'])
@admin_required
def reply(sub_id):
    status = request.form['status']
    reply_text = request.form['reply'].strip()
    with get_db() as conn:
        conn.execute('UPDATE submissions SET status=?, teacher_reply=? WHERE id=?', (status, reply_text, sub_id))
        conn.commit()
    log_event('INFO', 'Reply', f'Проверена работа ID={sub_id}: {status}')
    return redirect(request.referrer or url_for('dashboard'))

@app.route('/delete_submission/<int:sub_id>')
@login_required
def delete_submission(sub_id):
    with get_db() as conn:
        sub = conn.execute('SELECT * FROM submissions WHERE id=?', (sub_id,)).fetchone()
        if sub:
            if session['role'] == 'admin' or sub['user_id'] == session['user_id']:
                p = os.path.join(app.config['UPLOAD_FOLDER'], sub['filename'])
                if os.path.exists(p):
                    os.remove(p)
                conn.execute('DELETE FROM submissions WHERE id=?', (sub_id,))
                conn.commit()
                log_event('WARNING', 'Delete', f"Удален ответ {sub['original_name']}")
    return redirect(request.referrer or url_for('dashboard'))

@app.route('/logs')
@login_required
def logs():
    if session['role'] != 'admin':
        return redirect(url_for('dashboard'))
    with get_db() as conn:
        logs_list = conn.execute('SELECT * FROM logs ORDER BY id DESC LIMIT 200').fetchall()
    body = """
    <a href="{{ url_for('dashboard') }}" class="btn btn-secondary btn-sm mb-3">← Назад</a>
    <h3>Журнал</h3>
    <table class="table table-bordered bg-white">
      <thead class="table-dark"><tr><th>Время</th><th>Уровень</th><th>Источник</th><th>Сообщение</th></tr></thead>
      <tbody>
      {% for l in logs_list %}
        <tr>
          <td>{{ l.time }}</td>
          <td><span class="badge bg-{{ 'danger' if l.level=='ERROR' else 'warning text-dark' if l.level=='WARNING' else 'info text-dark' }}">{{ l.level }}</span></td>
          <td>{{ l.source }}</td>
          <td>{{ l.message }}</td>
        </tr>
      {% else %}
        <tr><td colspan="4">—</td></tr>
      {% endfor %}
      </tbody>
    </table>
    """
    return render_page(body, logs_list=logs_list)

if __name__ == '__main__':
    app.run(debug=True)