from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_socketio import SocketIO, emit, join_room
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from datetime import datetime
import os

app = Flask(__name__)
app.secret_key = "oasis_secret_key"
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///oasis.db'
app.config['UPLOAD_FOLDER'] = 'static/uploads'
os.makedirs('static/uploads', exist_ok=True)
db = SQLAlchemy(app)
socketio = SocketIO(app)

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    phone = db.Column(db.String(20))
    photo = db.Column(db.String(200), default='')

class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sender = db.Column(db.String(80), nullable=False)
    receiver = db.Column(db.String(80), nullable=False)
    content = db.Column(db.Text, nullable=False)
    msg_type = db.Column(db.String(20), default='text')
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    deleted = db.Column(db.Boolean, default=False)
    edited = db.Column(db.Boolean, default=False)

class Group(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    owner = db.Column(db.String(80), nullable=False)
    is_community = db.Column(db.Boolean, default=False)
    invite_link = db.Column(db.String(100), unique=True)

class GroupMember(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(db.Integer, db.ForeignKey('group.id'), nullable=False)
    username = db.Column(db.String(80), nullable=False)
    role = db.Column(db.String(20), default='member')

class GroupMessage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(db.Integer, db.ForeignKey('group.id'), nullable=False)
    sender = db.Column(db.String(80), nullable=False)
    content = db.Column(db.Text, nullable=False)
    msg_type = db.Column(db.String(20), default='text')
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    deleted = db.Column(db.Boolean, default=False)

with app.app_context():
    db.create_all()

@app.route("/")
def home():
    if "username" not in session:
        return redirect(url_for("login"))
    me = session['username']
    # Тільки чати де є повідомлення
    chats = db.session.query(Message.sender, Message.receiver)\
        .filter((Message.sender == me) | (Message.receiver == me))\
        .all()
    chat_users = set()
    for c in chats:
        other = c.receiver if c.sender == me else c.sender
        chat_users.add(other)
    users = User.query.filter(User.username.in_(chat_users)).all()
    # Групи
    my_groups = db.session.query(Group).join(GroupMember, Group.id == GroupMember.group_id)\
        .filter(GroupMember.username == me).all()
    return render_template("index.html", username=me, users=users, groups=my_groups)

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username").strip()
        password = request.form.get("password")
        phone = request.form.get("phone", "")
        if User.query.filter_by(username=username).first():
            return render_template("register.html", error="Це ім'я вже зайняте!")
        user = User(username=username, password=generate_password_hash(password), phone=phone)
        db.session.add(user)
        db.session.commit()
        session['username'] = username
        return redirect(url_for("home"))
    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username").strip()
        password = request.form.get("password")
        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password, password):
            session['username'] = username
            return redirect(url_for("home"))
        return render_template("login.html", error="Невірний логін або пароль!")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/search_users")
def search_users():
    q = request.args.get('q', '').replace('@', '').lower()
    me = session.get('username')
    users = User.query.filter(User.username.ilike(f'%{q}%'), User.username != me).limit(10).all()
    return jsonify([{'username': u.username} for u in users])

@app.route("/chat/<username>")
def chat(username):
    if "username" not in session:
        return redirect(url_for("login"))
    other = User.query.filter_by(username=username).first()
    if not other:
        return redirect(url_for("home"))
    messages = Message.query.filter(
        ((Message.sender == session['username']) & (Message.receiver == username)) |
        ((Message.sender == username) & (Message.receiver == session['username']))
    ).order_by(Message.timestamp.asc()).all()
    return render_template("chat.html", username=session['username'], other=username, messages=messages)

@app.route("/upload", methods=["POST"])
def upload():
    if "username" not in session:
        return jsonify({"error": "not logged in"}), 401
    file = request.files.get('file')
    if not file:
        return jsonify({"error": "no file"}), 400
    filename = secure_filename(f"{datetime.utcnow().timestamp()}_{file.filename}")
    filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    file.save(filepath)
    return jsonify({"url": f"/static/uploads/{filename}", "name": file.filename})

@app.route("/delete_message/<int:msg_id>", methods=["POST"])
def delete_message(msg_id):
    msg = Message.query.get(msg_id)
    if msg and msg.sender == session['username']:
        msg.deleted = True
        db.session.commit()
    return jsonify({"status": "ok"})

@app.route("/edit_message/<int:msg_id>", methods=["POST"])
def edit_message(msg_id):
    msg = Message.query.get(msg_id)
    if msg and msg.sender == session['username']:
        msg.content = request.json.get("content")
        msg.edited = True
        db.session.commit()
    return jsonify({"status": "ok"})

# Групи
@app.route("/create_group", methods=["POST"])
def create_group():
    me = session.get('username')
    name = request.json.get('name')
    is_community = request.json.get('is_community', False)
    if Group.query.filter_by(name=name).first():
        return jsonify({"error": "Назва вже зайнята"}), 400
    import uuid
    group = Group(name=name, owner=me, is_community=is_community, invite_link=str(uuid.uuid4())[:8])
    db.session.add(group)
    db.session.commit()
    member = GroupMember(group_id=group.id, username=me, role='owner')
    db.session.add(member)
    db.session.commit()
    return jsonify({"id": group.id, "name": group.name})

@app.route("/group/<int:group_id>")
def group_chat(group_id):
    if "username" not in session:
        return redirect(url_for("login"))
    me = session['username']
    group = Group.query.get_or_404(group_id)
    member = GroupMember.query.filter_by(group_id=group_id, username=me).first()
    if not member:
        return redirect(url_for("home"))
    messages = GroupMessage.query.filter_by(group_id=group_id).order_by(GroupMessage.timestamp.asc()).all()
    members = GroupMember.query.filter_by(group_id=group_id).all()
    return render_template("group_chat.html", username=me, group=group, messages=messages, members=members, my_role=member.role)

@app.route("/join_group/<invite>")
def join_group(invite):
    me = session.get('username')
    group = Group.query.filter_by(invite_link=invite).first()
    if not group:
        return "Не знайдено", 404
    if not GroupMember.query.filter_by(group_id=group.id, username=me).first():
        db.session.add(GroupMember(group_id=group.id, username=me, role='member'))
        db.session.commit()
    return redirect(url_for("group_chat", group_id=group.id))

# SocketIO
@socketio.on("send_message")
def handle_message(data):
    msg_type = data.get('type', 'text')
    msg = Message(sender=data['sender'], receiver=data['receiver'], content=data['content'], msg_type=msg_type)
    db.session.add(msg)
    db.session.commit()
    room = "_".join(sorted([data['sender'], data['receiver']]))
    emit("new_message", {
        "id": msg.id,
        "sender": data['sender'],
        "content": data['content'],
        "type": msg_type,
        "time": msg.timestamp.strftime("%H:%M")
    }, to=room)

@socketio.on("send_group_message")
def handle_group_message(data):
    me = data['sender']
    group_id = data['group_id']
    group = Group.query.get(group_id)
    member = GroupMember.query.filter_by(group_id=group_id, username=me).first()
    if group.is_community and member.role == 'member':
        return
    msg = GroupMessage(group_id=group_id, sender=me, content=data['content'], msg_type=data.get('type', 'text'))
    db.session.add(msg)
    db.session.commit()
    emit("new_group_message", {
        "id": msg.id,
        "sender": me,
        "content": data['content'],
        "type": data.get('type', 'text'),
        "time": msg.timestamp.strftime("%H:%M")
    }, to=f"group_{group_id}")

@socketio.on("join")
def on_join(data):
    room = "_".join(sorted([data['sender'], data['receiver']]))
    join_room(room)

@socketio.on("join_group")
def on_join_group(data):
    join_room(f"group_{data['group_id']}")
@app.route("/delete_group_message/<int:msg_id>", methods=["POST"])
def delete_group_message(msg_id):
    msg = GroupMessage.query.get(msg_id)
    me = session.get('username')
    if msg:
        member = GroupMember.query.filter_by(group_id=msg.group_id, username=me).first()
        if msg.sender == me or (member and member.role in ['owner', 'admin']):
            msg.deleted = True
            db.session.commit()
    return jsonify({"status": "ok"})

@app.route("/search_group")
def search_group():
    name = request.args.get('name', '')
    group = Group.query.filter_by(name=name, is_community=True).first()
    if not group:
        return jsonify({"error": "not found"}), 404
    return jsonify({"invite": group.invite_link})

if __name__ == "__main__":
    socketio.run(app, debug=True, host='0.0.0.0', port=5000)