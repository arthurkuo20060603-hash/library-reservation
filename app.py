from flask import Flask, render_template, request, redirect, url_for, flash, g
from flask_login import LoginManager, login_user, login_required, logout_user, current_user, UserMixin
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, IntegerField, TextAreaField, DateTimeField, SubmitField
from wtforms.validators import DataRequired, Length, EqualTo
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3
from config import Config
import os
from datetime import datetime

app = Flask(__name__)
app.config.from_object(Config)

login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.init_app(app)

# --- DB helper ---
def get_db():
    if 'db' not in g:
        os.makedirs(os.path.dirname(app.config['DATABASE']), exist_ok=True)
        g.db = sqlite3.connect(app.config['DATABASE'], detect_types=sqlite3.PARSE_DECLTYPES)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(exc):
    db = g.pop('db', None)
    if db is not None:
        db.close()

# --- User model for flask-login ---
class User(UserMixin):
    def __init__(self, row):
        self.id = row['id']
        self.username = row['username']
        self.email = row['email']
        self.password_hash = row['password_hash']
        self.is_admin = bool(row['is_admin'])

    def get_id(self):
        return str(self.id)

@login_manager.user_loader
def load_user(user_id):
    db = get_db()
    row = db.execute('SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()
    if row:
        return User(row)
    return None

# --- Forms ---
class RegisterForm(FlaskForm):
    username = StringField('Username', validators=[DataRequired(), Length(3, 50)])
    email = StringField('Email')
    password = PasswordField('Password', validators=[DataRequired(), Length(6, 128)])
    confirm = PasswordField('Confirm', validators=[DataRequired(), EqualTo('password')])
    submit = SubmitField('Register')

class LoginForm(FlaskForm):
    username = StringField('Username', validators=[DataRequired()])
    password = PasswordField('Password', validators=[DataRequired()])
    submit = SubmitField('Login')

class RoomForm(FlaskForm):
    name = StringField('Name', validators=[DataRequired()])
    capacity = IntegerField('Capacity', validators=[DataRequired()])
    equipment = StringField('Equipment (comma separated)')
    description = TextAreaField('Description')
    submit = SubmitField('Save')

class ReservationForm(FlaskForm):
    start_time = StringField('Start (YYYY-MM-DD HH:MM)', validators=[DataRequired()])
    end_time = StringField('End (YYYY-MM-DD HH:MM)', validators=[DataRequired()])
    purpose = StringField('Purpose', validators=[Length(max=200)])
    submit = SubmitField('Reserve')

# --- Routes ---
@app.route('/')
def index():
    return render_template('index.html')

# Register
@app.route('/register', methods=['GET','POST'])
def register():
    form = RegisterForm()
    if form.validate_on_submit():
        db = get_db()
        hashed = generate_password_hash(form.password.data)
        try:
            db.execute(
                'INSERT INTO users (username, email, password_hash) VALUES (?, ?, ?)',
                (form.username.data, form.email.data, hashed)
            )
            db.commit()
            flash('註冊成功，請登入', 'success')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('使用者名稱或 Email 已存在', 'danger')
    return render_template('register.html', form=form)

# Login
@app.route('/login', methods=['GET','POST'])
def login():
    form = LoginForm()
    if form.validate_on_submit():
        db = get_db()
        row = db.execute('SELECT * FROM users WHERE username = ?', (form.username.data,)).fetchone()
        if row and check_password_hash(row['password_hash'], form.password.data):
            user = User(row)
            login_user(user)
            flash('登入成功', 'success')
            return redirect(url_for('rooms'))
        flash('登入失敗，請檢查帳號密碼', 'danger')
    return render_template('login.html', form=form)

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('已登出', 'info')
    return redirect(url_for('index'))

# List rooms
@app.route('/rooms')
@login_required
def rooms():
    db = get_db()
    rooms = db.execute('SELECT * FROM rooms ORDER BY name').fetchall()
    return render_template('rooms.html', rooms=rooms)

# Room detail + schedule + reserve
@app.route('/rooms/<int:room_id>', methods=['GET','POST'])
@login_required
def room_detail(room_id):
    db = get_db()
    room = db.execute('SELECT * FROM rooms WHERE id = ?', (room_id,)).fetchone()
    if not room:
        flash('找不到該討論室', 'warning')
        return redirect(url_for('rooms'))

    form = ReservationForm()
    # show reservations for next 14 days (或可改日期參數)
    reservations = db.execute(
        "SELECT r.*, u.username FROM reservations r JOIN users u ON r.user_id=u.id WHERE r.room_id=? ORDER BY r.start_time",
        (room_id,)
    ).fetchall()

    if form.validate_on_submit():
        try:
            start = datetime.strptime(form.start_time.data.strip(), '%Y-%m-%d %H:%M')
            end = datetime.strptime(form.end_time.data.strip(), '%Y-%m-%d %H:%M')
        except ValueError:
            flash('日期格式錯誤，請使用 YYYY-MM-DD HH:MM', 'danger')
            return render_template('room_detail.html', room=room, reservations=reservations, form=form)

        if end <= start:
            flash('結束時間必須晚於開始時間', 'danger')
            return render_template('room_detail.html', room=room, reservations=reservations, form=form)

        # 避免重複預約：檢查是否有非 cancelled 的預約與此區間重疊
        overlap = db.execute("""
            SELECT * FROM reservations
            WHERE room_id = ?
              AND status != 'cancelled'
              AND NOT (end_time <= ? OR start_time >= ?)
        """, (room_id, start, end)).fetchone()

        if overlap:
            flash('時間衝突：該時段已有預約', 'danger')
            return render_template('room_detail.html', room=room, reservations=reservations, form=form)

        # 若無衝突，新增預約（預設 pending）
        db.execute(
            'INSERT INTO reservations (user_id, room_id, start_time, end_time, status, purpose) VALUES (?, ?, ?, ?, ?, ?)',
            (int(current_user.get_id()), room_id, start, end, 'pending', form.purpose.data)
        )
        db.commit()
        flash('預約送出，等待管理員審核', 'success')
        return redirect(url_for('room_detail', room_id=room_id))

    return render_template('room_detail.html', room=room, reservations=reservations, form=form)

# My reservations
@app.route('/my_reservations')
@login_required
def my_reservations():
    db = get_db()
    rows = db.execute('''
        SELECT r.*, rooms.name AS room_name
        FROM reservations r JOIN rooms ON r.room_id = rooms.id
        WHERE r.user_id = ?
        ORDER BY r.start_time DESC
    ''', (int(current_user.get_id()),)).fetchall()
    return render_template('my_reservations.html', reservations=rows)

# Cancel reservation (user)
@app.route('/reservations/<int:res_id>/cancel', methods=['POST'])
@login_required
def cancel_reservation(res_id):
    db = get_db()
    row = db.execute('SELECT * FROM reservations WHERE id = ?', (res_id,)).fetchone()
    if not row:
        flash('找不到該預約', 'warning')
        return redirect(url_for('my_reservations'))

    if int(row['user_id']) != int(current_user.get_id()) and not current_user.is_admin:
        flash('無權取消此預約', 'danger')
        return redirect(url_for('my_reservations'))

    db.execute("UPDATE reservations SET status='cancelled' WHERE id = ?", (res_id,))
    db.commit()
    flash('預約已取消', 'info')
    if current_user.is_admin:
        return redirect(url_for('admin_reservations'))
    return redirect(url_for('my_reservations'))

# ---------------- Admin routes ----------------
def admin_required(func):
    from functools import wraps
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            flash('需要管理員權限', 'danger')
            return redirect(url_for('index'))
        return func(*args, **kwargs)
    return wrapper

@app.route('/admin/rooms')
@login_required
@admin_required
def admin_rooms():
    db = get_db()
    rooms = db.execute('SELECT * FROM rooms ORDER BY name').fetchall()
    return render_template('admin_rooms.html', rooms=rooms)

@app.route('/admin/rooms/new', methods=['GET','POST'])
@login_required
@admin_required
def admin_create_room():
    form = RoomForm()
    db = get_db()
    if form.validate_on_submit():
        try:
            db.execute('INSERT INTO rooms (name, capacity, equipment, description) VALUES (?, ?, ?, ?)',
                       (form.name.data, form.capacity.data, form.equipment.data, form.description.data))
            db.commit()
            flash('討論室新增成功', 'success')
            return redirect(url_for('admin_rooms'))
        except sqlite3.IntegrityError:
            flash('討論室名稱已存在', 'danger')
    return render_template('room_form.html', form=form, action='新增')

@app.route('/admin/rooms/<int:room_id>/edit', methods=['GET','POST'])
@login_required
@admin_required
def admin_edit_room(room_id):
    db = get_db()
    row = db.execute('SELECT * FROM rooms WHERE id = ?', (room_id,)).fetchone()
    if not row:
        flash('找不到房間', 'warning')
        return redirect(url_for('admin_rooms'))
    form = RoomForm(obj=row)
    if form.validate_on_submit():
        db.execute('UPDATE rooms SET name=?, capacity=?, equipment=?, description=? WHERE id=?',
                   (form.name.data, form.capacity.data, form.equipment.data, form.description.data, room_id))
        db.commit()
        flash('已更新', 'success')
        return redirect(url_for('admin_rooms'))
    return render_template('room_form.html', form=form, action='編輯')

@app.route('/admin/rooms/<int:room_id>/delete', methods=['POST'])
@login_required
@admin_required
def admin_delete_room(room_id):
    db = get_db()
    db.execute('DELETE FROM rooms WHERE id = ?', (room_id,))
    db.commit()
    flash('已刪除討論室', 'info')
    return redirect(url_for('admin_rooms'))

@app.route('/admin/reservations')
@login_required
@admin_required
def admin_reservations():
    db = get_db()
    rows = db.execute('''
        SELECT r.*, u.username AS username, rooms.name AS room_name
        FROM reservations r
        JOIN users u ON r.user_id = u.id
        JOIN rooms ON r.room_id = rooms.id
        ORDER BY r.start_time DESC
    ''').fetchall()
    return render_template('admin_reservations.html', reservations=rows)

# Approve / reject reservation
@app.route('/admin/reservations/<int:res_id>/action', methods=['POST'])
@login_required
@admin_required
def admin_reservation_action(res_id):
    action = request.form.get('action')
    db = get_db()
    res = db.execute('SELECT * FROM reservations WHERE id = ?', (res_id,)).fetchone()
    if not res:
        flash('找不到該預約', 'warning')
        return redirect(url_for('admin_reservations'))

    if action == 'approve':
        # 在核准前再次檢查衝突（重要）
        start = datetime.fromisoformat(res['start_time'])
        end = datetime.fromisoformat(res['end_time'])
        overlap = db.execute("""
            SELECT * FROM reservations
            WHERE room_id = ?
              AND status != 'cancelled'
              AND id != ?
              AND NOT (end_time <= ? OR start_time >= ?)
        """, (res['room_id'], res_id, start, end)).fetchone()
        if overlap:
            flash('核准失敗：與其他預約時間衝突', 'danger')
        else:
            db.execute("UPDATE reservations SET status='approved' WHERE id = ?", (res_id,))
            db.commit()
            flash('已核准', 'success')
    elif action == 'reject':
        db.execute("UPDATE reservations SET status='rejected' WHERE id = ?", (res_id,))
        db.commit()
        flash('已拒絕', 'info')
    else:
        flash('未知動作', 'warning')
    return redirect(url_for('admin_reservations'))

# ------------------------------------------------

# Create an admin user helper (只在初始化或需要時手動呼叫)
@app.cli.command('create-admin')
def create_admin():
    db = get_db()
    username = input("Admin username: ")
    password = input("Password: ")
    hashed = generate_password_hash(password)
    try:
        db.execute('INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, ?)',
                   (username, hashed, 1))
        db.commit()
        print("Admin created.")
    except sqlite3.IntegrityError:
        print("Username exists.")

def init_rooms():
    db = get_db()
    count = db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0]
    if count == 0:
        db.execute("INSERT INTO rooms (name, capacity, equipment, description) VALUES (?, ?, ?, ?)",
                   ("討論室 A", 6, "白板, 投影機", "適合小組討論"))
        db.execute("INSERT INTO rooms (name, capacity, equipment, description) VALUES (?, ?, ?, ?)",
                   ("討論室 B", 4, "電視, HDMI", "適合簡報"))
        db.execute("INSERT INTO rooms (name, capacity, equipment, description) VALUES (?, ?, ?, ?)",
                   ("討論室 C", 10, "白板", "適合大型團隊"))
        db.commit()
        print("✔ 已建立預設討論室資料")

if __name__ == '__main__':
    with app.app_context():
        init_rooms()  # 如果有初始化討論室
    app.run(debug=True)
