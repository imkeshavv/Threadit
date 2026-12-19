from flask import Flask, render_template, request, redirect, session, url_for, jsonify, abort
from flask_mysqldb import MySQL
from werkzeug.security import generate_password_hash, check_password_hash
from markupsafe import Markup, escape
from dotenv import load_dotenv
from datetime import datetime, timedelta
from urllib.parse import urlparse
from email.message import EmailMessage
import MySQLdb.cursors
import os
import re
import secrets
import smtplib
import uuid

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', 'change-this-in-production')
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024
UPLOAD_FOLDER = os.path.join(app.root_path, 'static', 'uploads')
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}

app.config['MYSQL_HOST'] = os.getenv('MYSQL_HOST', 'localhost')
app.config['MYSQL_USER'] = os.getenv('MYSQL_USER', 'root')
app.config['MYSQL_PASSWORD'] = os.getenv('MYSQL_PASSWORD', '')
app.config['MYSQL_DB'] = os.getenv('MYSQL_DB', 'itt')

mysql = MySQL(app)


def is_admin():
    return session.get('role') == 'admin'


def is_safe_local_url(target):
    if not target:
        return False
    parsed = urlparse(target)
    return not parsed.scheme and not parsed.netloc and target.startswith('/')


def get_csrf_token():
    if 'csrf_token' not in session:
        session['csrf_token'] = secrets.token_hex(32)
    return session['csrf_token']


@app.before_request
def csrf_protect():
    if request.method == 'POST':
        token = session.get('csrf_token')
        submitted = request.form.get('csrf_token') or request.headers.get('X-CSRF-Token')
        if not token or not submitted or not secrets.compare_digest(token, submitted):
            abort(403, description="Invalid or missing CSRF token.")


@app.context_processor
def inject_globals():
    unread_count = 0
    if session.get('user_id'):
        try:
            cur = mysql.connection.cursor()
            cur.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id=%s AND is_read=0",
                (session['user_id'],)
            )
            unread_count = cur.fetchone()[0]
            cur.close()
        except Exception:
            unread_count = 0
    return dict(csrf_token=get_csrf_token(), unread_notifications=unread_count)


@app.template_filter('timeago')
def timeago_filter(dt):
    if not dt:
        return ''
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt)
        except ValueError:
            return dt
    diff = datetime.now() - dt
    secs = int(diff.total_seconds())
    if secs < 60:
        return 'just now'
    if secs < 3600:
        return f'{secs // 60}m ago'
    if secs < 86400:
        return f'{secs // 3600}h ago'
    days = secs // 86400
    if days < 30:
        return f'{days}d ago'
    return dt.strftime('%b %d, %Y')


@app.template_filter('format_post')
def format_post_filter(text):
    if not text:
        return ''
    escaped = str(escape(text))
    # Fenced code blocks ```...```
    escaped = re.sub(
        r'```(?:\w+)?\n?(.*?)```',
        r'<pre class="code-block"><code>\1</code></pre>',
        escaped,
        flags=re.DOTALL
    )
    # Inline code `...`
    escaped = re.sub(r'`([^`\n]+)`', r'<code class="inline-code">\1</code>', escaped)
    # Bold **...**
    escaped = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', escaped)
    # Preserve line breaks and highlight @mentions outside <pre>
    parts = re.split(r'(<pre class="code-block">.*?</pre>)', escaped, flags=re.DOTALL)
    for i, part in enumerate(parts):
        if not part.startswith('<pre class="code-block">'):
            part = re.sub(r'(?<![\w/])@([A-Za-z0-9_]{2,30})', r'<span class="mention">@\1</span>', part)
            parts[i] = part.replace('\n', '<br>')
    return Markup(''.join(parts))


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def notify_mentions(cursor, text, actor_id, actor_name, post_id, post_title):
    names = set(re.findall(r'(?<![\w/])@([A-Za-z0-9_]{2,30})', text or ''))
    for name in names:
        cursor.execute("SELECT id FROM users WHERE LOWER(name)=LOWER(%s)", (name,))
        row = cursor.fetchone()
        if row:
            target_id = row[0] if isinstance(row, tuple) else row['id']
            create_notification(
                cursor, target_id, actor_id, post_id,
                f"{actor_name} mentioned you in \"{post_title[:45]}\""
            )


def create_notification(cursor, target_user_id, actor_id, post_id, message):
    if not target_user_id or target_user_id == actor_id:
        return
    cursor.execute(
        "INSERT INTO notifications (user_id, actor_id, post_id, message) VALUES (%s, %s, %s, %s)",
        (target_user_id, actor_id, post_id, message[:255])
    )


def get_karma_badge(karma):
    if karma >= 50:
        return 'Top Voice'
    if karma >= 20:
        return 'Tech Mentor'
    if karma >= 5:
        return 'Contributor'
    return 'Newcomer'


def wants_json():
    return request.headers.get('X-Requested-With') == 'XMLHttpRequest' or \
           request.accept_mimetypes.best == 'application/json'


def send_reset_email(to_email, code):
    smtp_host = os.getenv('SMTP_HOST', '').strip()
    smtp_user = os.getenv('SMTP_USER', '').strip()
    smtp_pass = os.getenv('SMTP_PASS', '').strip()
    smtp_port = int(os.getenv('SMTP_PORT', '587'))
    if not smtp_host or not smtp_user or not smtp_pass:
        return False

    msg = EmailMessage()
    msg['Subject'] = 'MindMesh Password Reset Verification Code'
    msg['From'] = os.getenv('SMTP_FROM', smtp_user)
    msg['To'] = to_email
    msg.set_content(
        f"Your MindMesh password reset verification code is: {code}\n\n"
        "This code expires in 15 minutes. If you did not request this, please ignore this email."
    )
    with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
        server.starttls()
        server.login(smtp_user, smtp_pass)
        server.send_message(msg)
    return True


@app.route('/')
@app.route('/index')
def index():
    return render_template('index.html')


@app.route('/guest', methods=['GET', 'POST'])
def guest():
    if request.method == 'POST':
        guest_name = request.form.get('guest_name', '').strip()
        if guest_name:
            session['guest_name'] = guest_name
            return redirect('/home')
        return render_template('guest.html', msg="Please enter a name")
    return render_template('guest.html')


@app.route('/sign_up', methods=['GET', 'POST'])
def sign_up():
    if request.method == 'GET':
        session.clear()

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '').strip()

        if len(name) < 2:
            return render_template('sign_up.html', msg="Name must be at least 2 characters.")
        if len(password) < 6:
            return render_template('sign_up.html', msg="Password must be at least 6 characters.")

        cursor = mysql.connection.cursor()
        cursor.execute("SELECT id FROM users WHERE email=%s OR LOWER(name)=LOWER(%s)", (email, name))
        if cursor.fetchone():
            cursor.close()
            return render_template('sign_up.html', msg="Username or email already exists. Try another.")

        hashed_pw = generate_password_hash(password)
        cursor.execute(
            "INSERT INTO users (name, email, password, role) VALUES (%s, %s, %s, %s)",
            (name, email, hashed_pw, 'member')
        )
        mysql.connection.commit()
        cursor.close()

        return redirect(url_for('sign_in', success="Account created successfully! Please login."))

    return render_template('sign_up.html', msg='')


@app.route('/sign_in', methods=['GET', 'POST'])
def sign_in():
    if request.method == 'GET':
        session.clear()
    success = request.args.get('success')

    if request.method == 'POST':
        identifier = (request.form.get('identifier') or request.form.get('email') or '').strip()
        password = request.form.get('password', '').strip()

        cursor = mysql.connection.cursor()
        cursor.execute(
            "SELECT id, name, role, password FROM users WHERE email=%s OR LOWER(name)=LOWER(%s)",
            (identifier, identifier)
        )
        user = cursor.fetchone()
        cursor.close()

        if user and check_password_hash(user[3], password):
            session['user_id'] = user[0]
            session['user_name'] = user[1]
            session['role'] = user[2]
            session.pop('guest_name', None)
            return redirect('/home')

        return render_template('sign_in.html', msg="Invalid username/email or password.", success=success)

    return render_template('sign_in.html', msg='', success=success)


@app.route('/forgot_password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        cursor = mysql.connection.cursor()
        cursor.execute("SELECT id FROM users WHERE email=%s", (email,))
        user = cursor.fetchone()
        if not user:
            cursor.close()
            return render_template('forgot_password.html', msg="No account found with that email.")

        code = f"{secrets.randbelow(900000) + 100000}"
        hashed_code = generate_password_hash(code)
        expires_at = datetime.now() + timedelta(minutes=15)

        cursor.execute(
            "UPDATE users SET reset_token=%s, reset_expires=%s WHERE id=%s",
            (hashed_code, expires_at, user[0])
        )
        mysql.connection.commit()
        cursor.close()

        sent = False
        try:
            sent = send_reset_email(email, code)
        except Exception:
            sent = False

        if sent:
            return redirect(url_for('reset_password', email=email, sent=1))
        # Dev/local fallback when SMTP is not configured in .env
        return render_template(
            'reset_password.html',
            email=email,
            dev_code=code,
            success="Verification code generated (SMTP not configured in .env — using local code)."
        )

    return render_template('forgot_password.html')


@app.route('/reset_password', methods=['GET', 'POST'])
def reset_password():
    email = (request.args.get('email') or request.form.get('email') or '').strip()
    sent = request.args.get('sent')
    success = "Verification code sent to your email." if sent else None

    if request.method == 'POST':
        code = request.form.get('code', '').strip()
        new_password = request.form.get('password', '').strip()

        if len(new_password) < 6:
            return render_template('reset_password.html', email=email, msg="Password must be at least 6 characters.")

        cursor = mysql.connection.cursor()
        cursor.execute(
            "SELECT id, reset_token, reset_expires FROM users WHERE email=%s",
            (email,)
        )
        user = cursor.fetchone()

        if not user or not user[1] or not user[2]:
            cursor.close()
            return render_template('reset_password.html', email=email, msg="No active reset request for this email.")

        if datetime.now() > user[2]:
            cursor.close()
            return render_template('reset_password.html', email=email, msg="Verification code expired. Please request a new one.")

        if not check_password_hash(user[1], code):
            cursor.close()
            return render_template('reset_password.html', email=email, msg="Invalid verification code.")

        hashed_pw = generate_password_hash(new_password)
        cursor.execute(
            "UPDATE users SET password=%s, reset_token=NULL, reset_expires=NULL WHERE id=%s",
            (hashed_pw, user[0])
        )
        mysql.connection.commit()
        cursor.close()
        return redirect(url_for('sign_in', success="Password reset successfully! Please sign in."))

    return render_template('reset_password.html', email=email, success=success)


@app.route('/admin_login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'GET':
        session.clear()

    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '').strip()
        secret_word = request.form.get('secret_word', '').strip()

        cursor = mysql.connection.cursor()
        cursor.execute(
            "SELECT id, name, role, password, secret_word FROM users WHERE email=%s AND role='admin'",
            (email,)
        )
        user = cursor.fetchone()
        cursor.close()

        if user and check_password_hash(user[3], password) and user[4] == secret_word:
            session['user_id'] = user[0]
            session['user_name'] = user[1]
            session['role'] = user[2]
            session.pop('guest_name', None)
            return redirect('/home')

        return render_template('admin_login.html', msg="Invalid credentials. All 3 fields must be correct.")

    return render_template('admin_login.html', msg='')


@app.route('/home')
def home():
    guest_name = session.get('guest_name')
    user_id = session.get('user_id')
    sort = request.args.get('sort', 'trending')
    feed = request.args.get('feed', 'all')
    category_filter = request.args.get('category', '').strip()
    search_q = request.args.get('q', '').strip()
    page = max(1, request.args.get('page', 1, type=int))
    per_page = 10
    offset = (page - 1) * per_page

    where_clauses = []
    params = []

    if feed == 'following' and user_id:
        where_clauses.append("p.category_id IN (SELECT category_id FROM topic_follows WHERE user_id = %s)")
        params.append(user_id)
    if category_filter:
        where_clauses.append("c.name = %s")
        params.append(category_filter)
    if search_q:
        where_clauses.append("(p.title LIKE %s OR p.content LIKE %s OR u.name LIKE %s)")
        like_q = f"%{search_q}%"
        params.extend([like_q, like_q, like_q])

    where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

    order_map = {
        'new': 'p.id DESC',
        'top': '(likes - dislikes) DESC, p.id DESC',
        'discussed': 'comment_count DESC, p.id DESC',
        'trending': '((likes - dislikes + comment_count * 2) / POW(GREATEST(TIMESTAMPDIFF(HOUR, p.timestamp, NOW()), 1) + 2, 1.5)) DESC, p.id DESC',
        'hot': '((likes - dislikes + comment_count * 2) / POW(GREATEST(TIMESTAMPDIFF(HOUR, p.timestamp, NOW()), 1) + 2, 1.5)) DESC, p.id DESC'
    }
    order_sql = order_map.get(sort, order_map['trending'])

    cursor = mysql.connection.cursor(MySQLdb.cursors.DictCursor)

    cursor.execute(f"""
        SELECT COUNT(*) AS total
        FROM posts p
        JOIN users u ON p.author_id = u.id
        LEFT JOIN categories c ON p.category_id = c.id
        {where_sql}
    """, tuple(params))
    total_posts = cursor.fetchone()['total']
    total_pages = max(1, (total_posts + per_page - 1) // per_page)

    uid_param = user_id if user_id else -1
    query = f"""
        SELECT p.id, p.title, p.content, p.image_path, p.timestamp, p.author_id,
               u.name AS author,
               COALESCE(c.name, 'General') AS category,
               (SELECT COUNT(*) FROM likes l WHERE l.post_id = p.id) AS likes,
               (SELECT COUNT(*) FROM dislikes d WHERE d.post_id = p.id) AS dislikes,
               (SELECT COUNT(*) FROM comments cm WHERE cm.post_id = p.id) AS comment_count,
               EXISTS(SELECT 1 FROM likes l2 WHERE l2.post_id = p.id AND l2.user_id = %s) AS user_liked,
               EXISTS(SELECT 1 FROM dislikes d2 WHERE d2.post_id = p.id AND d2.user_id = %s) AS user_disliked,
               EXISTS(SELECT 1 FROM bookmarks b WHERE b.post_id = p.id AND b.user_id = %s) AS is_bookmarked,
               EXISTS(SELECT 1 FROM polls pl WHERE pl.post_id = p.id) AS has_poll
        FROM posts p
        JOIN users u ON p.author_id = u.id
        LEFT JOIN categories c ON p.category_id = c.id
        {where_sql}
        ORDER BY {order_sql}
        LIMIT %s OFFSET %s
    """
    cursor.execute(query, tuple([uid_param, uid_param, uid_param] + params + [per_page, offset]))
    posts = cursor.fetchall()

    cursor.execute("""
        SELECT c.id, c.name, COUNT(p.id) AS post_count,
               EXISTS(SELECT 1 FROM topic_follows tf WHERE tf.category_id = c.id AND tf.user_id = %s) AS is_following
        FROM categories c
        LEFT JOIN posts p ON p.category_id = c.id
        GROUP BY c.id, c.name
        ORDER BY post_count DESC, c.name ASC
    """, (uid_param,))
    categories = cursor.fetchall()
    cursor.close()

    return render_template(
        'home.html',
        guest_name=guest_name,
        posts=posts,
        categories=categories,
        sort=sort,
        feed=feed,
        active_category=category_filter,
        search_q=search_q,
        page=page,
        total_pages=total_pages
    )


@app.route('/post/<int:post_id>')
def view_post(post_id):
    user_id = session.get('user_id')
    uid_param = user_id if user_id else -1
    cursor = mysql.connection.cursor(MySQLdb.cursors.DictCursor)

    cursor.execute("""
        SELECT p.id, p.title, p.content, p.image_path, p.timestamp, p.author_id, p.category_id,
               u.name AS author,
               COALESCE(c.name, 'General') AS category,
               (SELECT COUNT(*) FROM likes WHERE post_id=p.id) AS likes,
               (SELECT COUNT(*) FROM dislikes WHERE post_id=p.id) AS dislikes,
               EXISTS(SELECT 1 FROM likes WHERE post_id=p.id AND user_id=%s) AS user_liked,
               EXISTS(SELECT 1 FROM dislikes WHERE post_id=p.id AND user_id=%s) AS user_disliked,
               EXISTS(SELECT 1 FROM bookmarks WHERE post_id=p.id AND user_id=%s) AS is_bookmarked
        FROM posts p
        JOIN users u ON p.author_id = u.id
        LEFT JOIN categories c ON p.category_id = c.id
        WHERE p.id=%s
    """, (uid_param, uid_param, uid_param, post_id))
    post = cursor.fetchone()

    if not post:
        cursor.close()
        return "Post not found", 404

    cursor.execute("""
        SELECT c.id, c.comment, c.parent_id, c.created_at, c.user_id, u.name AS author,
               COALESCE((SELECT SUM(vote) FROM comment_votes cv WHERE cv.comment_id = c.id), 0) AS score,
               COALESCE((SELECT vote FROM comment_votes cv2 WHERE cv2.comment_id = c.id AND cv2.user_id = %s), 0) AS user_vote
        FROM comments c
        JOIN users u ON c.user_id = u.id
        WHERE c.post_id=%s
        ORDER BY c.id ASC
    """, (uid_param, post_id))
    raw_comments = cursor.fetchall()

    comment_map = {}
    top_comments = []
    for c in raw_comments:
        c['replies'] = []
        comment_map[c['id']] = c
    for c in raw_comments:
        pid = c.get('parent_id')
        if pid and pid in comment_map:
            comment_map[pid]['replies'].append(c)
        else:
            top_comments.append(c)
    top_comments.reverse()

    # Poll if present
    cursor.execute("SELECT id, question FROM polls WHERE post_id=%s", (post_id,))
    poll = cursor.fetchone()
    poll_options = []
    user_voted_option = None
    total_poll_votes = 0
    if poll:
        cursor.execute("""
            SELECT po.id, po.option_text, COUNT(pv.id) AS votes
            FROM poll_options po
            LEFT JOIN poll_votes pv ON pv.option_id = po.id
            WHERE po.poll_id = %s
            GROUP BY po.id, po.option_text
            ORDER BY po.id ASC
        """, (poll['id'],))
        poll_options = cursor.fetchall()
        total_poll_votes = sum(o['votes'] for o in poll_options)
        if user_id:
            cursor.execute(
                "SELECT option_id FROM poll_votes WHERE poll_id=%s AND user_id=%s",
                (poll['id'], user_id)
            )
            voted = cursor.fetchone()
            if voted:
                user_voted_option = voted['option_id']

    # Related posts in same category
    related_posts = []
    if post['category_id']:
        cursor.execute("""
            SELECT p.id, p.title, u.name AS author,
                   (SELECT COUNT(*) FROM likes WHERE post_id=p.id) AS likes
            FROM posts p
            JOIN users u ON p.author_id = u.id
            WHERE p.category_id=%s AND p.id != %s
            ORDER BY p.id DESC
            LIMIT 4
        """, (post['category_id'], post_id))
        related_posts = cursor.fetchall()

    cursor.close()

    return render_template(
        'post_detail.html',
        post=post,
        comments=top_comments,
        total_comments=len(raw_comments),
        poll=poll,
        poll_options=poll_options,
        total_poll_votes=total_poll_votes,
        user_voted_option=user_voted_option,
        related_posts=related_posts
    )


@app.route('/create_post', methods=['GET', 'POST'])
def create_post():
    if 'user_id' not in session:
        return redirect(url_for('sign_in'))

    cursor = mysql.connection.cursor()
    cursor.execute("SELECT name FROM categories ORDER BY name ASC")
    categories = [row[0] for row in cursor.fetchall()]

    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        content = request.form.get('content', '').strip()
        category = request.form.get('category')
        new_category = request.form.get('new_category', '').strip()
        poll_question = request.form.get('poll_question', '').strip()
        poll_options_raw = [o.strip() for o in request.form.getlist('poll_options[]') if o.strip()]

        if len(title) < 3:
            cursor.close()
            return render_template('post_create.html', categories=categories,
                                   msg="Title must be at least 3 characters.")
        if len(content) < 10:
            cursor.close()
            return render_template('post_create.html', categories=categories,
                                   msg="Content must be at least 10 characters.")

        if new_category:
            cursor.execute(
                "SELECT id FROM categories WHERE LOWER(name) = LOWER(%s)",
                (new_category,)
            )
            existing = cursor.fetchone()
            if existing:
                category_id = existing[0]
            else:
                cursor.execute("INSERT INTO categories (name) VALUES (%s)", (new_category,))
                mysql.connection.commit()
                category_id = cursor.lastrowid
        else:
            cursor.execute("SELECT id FROM categories WHERE name=%s", (category,))
            cat = cursor.fetchone()
            if not cat:
                cursor.close()
                return render_template('post_create.html', categories=categories,
                                       msg="Please select a valid category.")
            category_id = cat[0]

        image_path = None
        img_file = request.files.get('image')
        if img_file and img_file.filename:
            if not allowed_file(img_file.filename):
                cursor.close()
                return render_template('post_create.html', categories=categories,
                                       msg="Invalid image type. Use png, jpg, jpeg, gif, or webp.")
            os.makedirs(UPLOAD_FOLDER, exist_ok=True)
            ext = img_file.filename.rsplit('.', 1)[1].lower()
            fname = f"{uuid.uuid4().hex}.{ext}"
            img_file.save(os.path.join(UPLOAD_FOLDER, fname))
            image_path = f"uploads/{fname}"

        cursor.execute(
            "INSERT INTO posts (title, content, image_path, author_id, category_id) VALUES (%s, %s, %s, %s, %s)",
            (title, content, image_path, session['user_id'], category_id)
        )
        post_id = cursor.lastrowid
        notify_mentions(cursor, content, session['user_id'], session.get('user_name', 'Someone'), post_id, title)

        if poll_question and len(poll_options_raw) >= 2:
            cursor.execute(
                "INSERT INTO polls (post_id, question) VALUES (%s, %s)",
                (post_id, poll_question[:200])
            )
            poll_id = cursor.lastrowid
            for opt in poll_options_raw[:6]:
                cursor.execute(
                    "INSERT INTO poll_options (poll_id, option_text) VALUES (%s, %s)",
                    (poll_id, opt[:120])
                )

        mysql.connection.commit()
        cursor.close()
        return redirect(url_for('view_post', post_id=post_id))

    cursor.close()
    return render_template('post_create.html', categories=categories)


@app.route('/post/<int:post_id>/edit', methods=['GET', 'POST'])
@app.route('/admin/edit_post/<int:post_id>', methods=['GET', 'POST'])
def edit_post(post_id):
    if 'user_id' not in session:
        return redirect(url_for('sign_in'))

    cursor = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
    cursor.execute("SELECT id, title, content, author_id FROM posts WHERE id=%s", (post_id,))
    post = cursor.fetchone()

    if not post:
        cursor.close()
        return "Post not found", 404
    if not is_admin() and post['author_id'] != session['user_id']:
        cursor.close()
        return "Unauthorized", 403

    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        content = request.form.get('content', '').strip()
        if len(title) < 3 or len(content) < 10:
            cursor.close()
            return render_template('edit_post.html', post=post,
                                   msg="Title (≥3) and content (≥10) are required.")
        cursor.execute(
            "UPDATE posts SET title=%s, content=%s WHERE id=%s",
            (title, content, post_id)
        )
        mysql.connection.commit()
        cursor.close()
        return redirect(url_for('view_post', post_id=post_id))

    cursor.close()
    return render_template('edit_post.html', post=post)


@app.route('/post/<int:post_id>/delete', methods=['POST'])
@app.route('/admin/delete_post/<int:post_id>', methods=['POST'])
def delete_post(post_id):
    if 'user_id' not in session:
        return redirect(url_for('sign_in'))

    cursor = mysql.connection.cursor()
    cursor.execute("SELECT author_id FROM posts WHERE id=%s", (post_id,))
    row = cursor.fetchone()
    if not row:
        cursor.close()
        return "Post not found", 404
    if not is_admin() and row[0] != session['user_id']:
        cursor.close()
        return "Unauthorized", 403

    cursor.execute("DELETE FROM comments WHERE post_id=%s", (post_id,))
    cursor.execute("DELETE FROM likes WHERE post_id=%s", (post_id,))
    cursor.execute("DELETE FROM dislikes WHERE post_id=%s", (post_id,))
    cursor.execute("DELETE FROM bookmarks WHERE post_id=%s", (post_id,))
    cursor.execute("DELETE FROM notifications WHERE post_id=%s", (post_id,))
    cursor.execute("DELETE FROM polls WHERE post_id=%s", (post_id,))
    cursor.execute("DELETE FROM posts WHERE id=%s", (post_id,))
    mysql.connection.commit()
    cursor.close()
    return redirect('/home')


@app.route('/comment/<int:comment_id>/delete', methods=['POST'])
@app.route('/admin/delete_comment/<int:comment_id>', methods=['POST'])
def delete_comment(comment_id):
    if 'user_id' not in session:
        return redirect(url_for('sign_in'))

    cursor = mysql.connection.cursor()
    cursor.execute("SELECT post_id, user_id FROM comments WHERE id=%s", (comment_id,))
    row = cursor.fetchone()
    if not row:
        cursor.close()
        return redirect('/home')
    if not is_admin() and row[1] != session['user_id']:
        cursor.close()
        return "Unauthorized", 403

    cursor.execute("DELETE FROM comments WHERE id=%s", (comment_id,))
    mysql.connection.commit()
    cursor.close()
    return redirect(url_for('view_post', post_id=row[0]))


@app.route('/comment/<int:comment_id>/edit', methods=['GET', 'POST'])
@app.route('/admin/edit_comment/<int:comment_id>', methods=['GET', 'POST'])
def edit_comment(comment_id):
    if 'user_id' not in session:
        return redirect(url_for('sign_in'))

    cursor = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
    cursor.execute(
        "SELECT id, comment, post_id, user_id FROM comments WHERE id=%s",
        (comment_id,)
    )
    comment = cursor.fetchone()

    if not comment:
        cursor.close()
        return "Comment not found", 404
    if not is_admin() and comment['user_id'] != session['user_id']:
        cursor.close()
        return "Unauthorized", 403

    if request.method == 'POST':
        new_comment = request.form.get('comment', '').strip()
        if new_comment:
            cursor.execute(
                "UPDATE comments SET comment=%s WHERE id=%s",
                (new_comment, comment_id)
            )
            mysql.connection.commit()
        cursor.close()
        redirect_to = request.form.get('redirect_to', '')
        if is_safe_local_url(redirect_to):
            return redirect(redirect_to)
        return redirect(url_for('view_post', post_id=comment['post_id']))

    cursor.close()
    return render_template('edit_comment.html', comment=comment)


def _toggle_reaction(post_id, kind):
    user_id = session['user_id']
    cursor = mysql.connection.cursor()
    cursor.execute("SELECT author_id, title FROM posts WHERE id=%s", (post_id,))
    post_row = cursor.fetchone()
    if not post_row:
        cursor.close()
        return None

    table = 'likes' if kind == 'like' else 'dislikes'
    other_table = 'dislikes' if kind == 'like' else 'likes'

    cursor.execute(f"SELECT id FROM {table} WHERE post_id=%s AND user_id=%s", (post_id, user_id))
    already = cursor.fetchone()

    if already:
        cursor.execute(f"DELETE FROM {table} WHERE post_id=%s AND user_id=%s", (post_id, user_id))
        active = False
    else:
        cursor.execute(f"DELETE FROM {other_table} WHERE post_id=%s AND user_id=%s", (post_id, user_id))
        cursor.execute(f"INSERT IGNORE INTO {table} (post_id, user_id) VALUES (%s, %s)", (post_id, user_id))
        active = True
        if kind == 'like':
            create_notification(
                cursor, post_row[0], user_id, post_id,
                f"{session.get('user_name', 'Someone')} liked your post \"{post_row[1][:50]}\""
            )

    mysql.connection.commit()
    cursor.execute("SELECT COUNT(*) FROM likes WHERE post_id=%s", (post_id,))
    likes_count = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM dislikes WHERE post_id=%s", (post_id,))
    dislikes_count = cursor.fetchone()[0]
    cursor.close()
    return {
        'likes': likes_count,
        'dislikes': dislikes_count,
        'score': likes_count - dislikes_count,
        'user_liked': (kind == 'like' and active),
        'user_disliked': (kind == 'dislike' and active)
    }


@app.route('/like/<int:post_id>', methods=['POST'])
def like_post(post_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Sign in required'}), 401 if wants_json() else redirect('/home')

    result = _toggle_reaction(post_id, 'like')
    if result is None:
        return jsonify({'error': 'Post not found'}), 404
    if wants_json():
        return jsonify(result)
    return redirect(url_for('view_post', post_id=post_id))


@app.route('/dislike/<int:post_id>', methods=['POST'])
def dislike_post(post_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Sign in required'}), 401 if wants_json() else redirect('/home')

    result = _toggle_reaction(post_id, 'dislike')
    if result is None:
        return jsonify({'error': 'Post not found'}), 404
    if wants_json():
        return jsonify(result)
    return redirect(url_for('view_post', post_id=post_id))


@app.route('/bookmark/<int:post_id>', methods=['POST'])
def toggle_bookmark(post_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Sign in required'}), 401 if wants_json() else redirect('/home')

    user_id = session['user_id']
    cursor = mysql.connection.cursor()
    cursor.execute("SELECT id FROM bookmarks WHERE post_id=%s AND user_id=%s", (post_id, user_id))
    exists = cursor.fetchone()
    if exists:
        cursor.execute("DELETE FROM bookmarks WHERE post_id=%s AND user_id=%s", (post_id, user_id))
        bookmarked = False
    else:
        cursor.execute("INSERT IGNORE INTO bookmarks (post_id, user_id) VALUES (%s, %s)", (post_id, user_id))
        bookmarked = True
    mysql.connection.commit()
    cursor.close()

    if wants_json():
        return jsonify({'bookmarked': bookmarked})
    return redirect(url_for('view_post', post_id=post_id))


@app.route('/poll/vote/<int:option_id>', methods=['POST'])
def vote_poll(option_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Sign in required'}), 401 if wants_json() else redirect('/home')

    user_id = session['user_id']
    cursor = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
    cursor.execute("""
        SELECT po.poll_id, pl.post_id
        FROM poll_options po
        JOIN polls pl ON pl.id = po.poll_id
        WHERE po.id = %s
    """, (option_id,))
    row = cursor.fetchone()
    if not row:
        cursor.close()
        return jsonify({'error': 'Option not found'}), 404

    poll_id = row['poll_id']
    post_id = row['post_id']
    cursor.execute(
        """INSERT INTO poll_votes (poll_id, option_id, user_id)
           VALUES (%s, %s, %s)
           ON DUPLICATE KEY UPDATE option_id = VALUES(option_id)""",
        (poll_id, option_id, user_id)
    )
    mysql.connection.commit()

    cursor.execute("""
        SELECT po.id, po.option_text, COUNT(pv.id) AS votes
        FROM poll_options po
        LEFT JOIN poll_votes pv ON pv.option_id = po.id
        WHERE po.poll_id = %s
        GROUP BY po.id, po.option_text
        ORDER BY po.id ASC
    """, (poll_id,))
    options = cursor.fetchall()
    cursor.close()
    total = sum(o['votes'] for o in options)

    if wants_json():
        return jsonify({'options': options, 'total': total, 'selected': option_id})
    return redirect(url_for('view_post', post_id=post_id))


@app.route('/comment/<int:post_id>', methods=['POST'])
def comment_post(post_id):
    if 'user_id' not in session:
        return redirect('/home')

    comment = request.form.get('comment', '').strip()
    parent_id = request.form.get('parent_id', type=int)
    if len(comment) < 1:
        return redirect(url_for('view_post', post_id=post_id))

    cursor = mysql.connection.cursor()
    cursor.execute("SELECT author_id, title FROM posts WHERE id=%s", (post_id,))
    post_row = cursor.fetchone()
    if not post_row:
        cursor.close()
        return "Post not found", 404

    valid_parent = None
    parent_author_id = None
    if parent_id:
        cursor.execute("SELECT id, user_id FROM comments WHERE id=%s AND post_id=%s", (parent_id, post_id))
        p_row = cursor.fetchone()
        if p_row:
            valid_parent = p_row[0]
            parent_author_id = p_row[1]

    cursor.execute(
        "INSERT INTO comments (post_id, user_id, parent_id, comment) VALUES (%s, %s, %s, %s)",
        (post_id, session['user_id'], valid_parent, comment)
    )

    actor_name = session.get('user_name', 'Someone')
    if parent_author_id:
        create_notification(
            cursor, parent_author_id, session['user_id'], post_id,
            f"{actor_name} replied to your comment on \"{post_row[1][:45]}\""
        )
    else:
        create_notification(
            cursor, post_row[0], session['user_id'], post_id,
            f"{actor_name} commented on your post \"{post_row[1][:45]}\""
        )

    notify_mentions(cursor, comment, session['user_id'], actor_name, post_id, post_row[1])
    mysql.connection.commit()
    cursor.close()
    return redirect(url_for('view_post', post_id=post_id))


@app.route('/topic/follow/<int:category_id>', methods=['POST'])
def toggle_topic_follow(category_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Sign in required'}), 401 if wants_json() else redirect('/home')

    user_id = session['user_id']
    cursor = mysql.connection.cursor()
    cursor.execute("SELECT id FROM topic_follows WHERE user_id=%s AND category_id=%s", (user_id, category_id))
    exists = cursor.fetchone()
    if exists:
        cursor.execute("DELETE FROM topic_follows WHERE user_id=%s AND category_id=%s", (user_id, category_id))
        following = False
    else:
        cursor.execute("INSERT IGNORE INTO topic_follows (user_id, category_id) VALUES (%s, %s)", (user_id, category_id))
        following = True
    mysql.connection.commit()
    cursor.close()

    if wants_json():
        return jsonify({'following': following})
    return redirect(url_for('home'))


@app.route('/comment/<int:comment_id>/vote', methods=['POST'])
def vote_comment(comment_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Sign in required'}), 401 if wants_json() else redirect('/home')

    vote_val = request.form.get('vote', type=int)
    if vote_val not in (1, -1):
        return jsonify({'error': 'Invalid vote'}), 400

    user_id = session['user_id']
    cursor = mysql.connection.cursor()
    cursor.execute("SELECT post_id FROM comments WHERE id=%s", (comment_id,))
    c_row = cursor.fetchone()
    if not c_row:
        cursor.close()
        return jsonify({'error': 'Comment not found'}), 404

    cursor.execute("SELECT vote FROM comment_votes WHERE comment_id=%s AND user_id=%s", (comment_id, user_id))
    existing = cursor.fetchone()
    if existing and existing[0] == vote_val:
        cursor.execute("DELETE FROM comment_votes WHERE comment_id=%s AND user_id=%s", (comment_id, user_id))
        new_user_vote = 0
    else:
        cursor.execute(
            """INSERT INTO comment_votes (comment_id, user_id, vote)
               VALUES (%s, %s, %s)
               ON DUPLICATE KEY UPDATE vote = VALUES(vote)""",
            (comment_id, user_id, vote_val)
        )
        new_user_vote = vote_val

    mysql.connection.commit()
    cursor.execute("SELECT COALESCE(SUM(vote), 0) FROM comment_votes WHERE comment_id=%s", (comment_id,))
    score = int(cursor.fetchone()[0])
    cursor.close()

    if wants_json():
        return jsonify({'score': score, 'user_vote': new_user_vote})
    return redirect(url_for('view_post', post_id=c_row[0]))


@app.route('/admin')
def admin_dashboard():
    if not is_admin():
        return "Unauthorized", 403

    cursor = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
    cursor.execute("""
        SELECT
            (SELECT COUNT(*) FROM users) AS total_users,
            (SELECT COUNT(*) FROM posts) AS total_posts,
            (SELECT COUNT(*) FROM comments) AS total_comments,
            (SELECT COUNT(*) FROM contact_messages) AS total_messages
    """)
    stats = cursor.fetchone()

    cursor.execute("SELECT id, name, email, role, created_at FROM users ORDER BY id DESC LIMIT 50")
    users = cursor.fetchall()

    cursor.execute("SELECT id, name, email, message, created_at FROM contact_messages ORDER BY id DESC LIMIT 20")
    messages = cursor.fetchall()

    cursor.execute("""
        SELECT p.id, p.title, p.timestamp, u.name AS author, COALESCE(c.name, 'General') AS category
        FROM posts p
        JOIN users u ON p.author_id = u.id
        LEFT JOIN categories c ON p.category_id = c.id
        ORDER BY p.id DESC LIMIT 20
    """)
    posts = cursor.fetchall()
    cursor.close()

    return render_template('admin.html', stats=stats, users=users, messages=messages, posts=posts)


@app.route('/admin/user/<int:target_id>/toggle_role', methods=['POST'])
def admin_toggle_role(target_id):
    if not is_admin():
        return "Unauthorized", 403
    if target_id == session.get('user_id'):
        return redirect(url_for('admin_dashboard'))

    cursor = mysql.connection.cursor()
    cursor.execute("SELECT role FROM users WHERE id=%s", (target_id,))
    row = cursor.fetchone()
    if row:
        new_role = 'member' if row[0] == 'admin' else 'admin'
        cursor.execute("UPDATE users SET role=%s WHERE id=%s", (new_role, target_id))
        mysql.connection.commit()
    cursor.close()
    return redirect(url_for('admin_dashboard'))


@app.route('/user/<int:user_id>', methods=['GET', 'POST'])
def user_profile(user_id):
    cursor = mysql.connection.cursor(MySQLdb.cursors.DictCursor)

    if request.method == 'POST':
        if session.get('user_id') != user_id:
            cursor.close()
            return "Unauthorized", 403
        bio = request.form.get('bio', '').strip()[:300]
        cursor.execute("UPDATE users SET bio=%s WHERE id=%s", (bio, user_id))
        mysql.connection.commit()
        cursor.close()
        return redirect(url_for('user_profile', user_id=user_id))

    cursor.execute(
        "SELECT id, name, role, bio, created_at FROM users WHERE id=%s",
        (user_id,)
    )
    profile = cursor.fetchone()
    if not profile:
        cursor.close()
        return "User not found", 404

    cursor.execute("""
        SELECT
            (SELECT COUNT(*) FROM likes l JOIN posts p ON l.post_id = p.id WHERE p.author_id = %s) -
            (SELECT COUNT(*) FROM dislikes d JOIN posts p ON d.post_id = p.id WHERE p.author_id = %s) AS karma
    """, (user_id, user_id))
    karma = cursor.fetchone()['karma'] or 0

    cursor.execute("""
        SELECT p.id, p.title, p.timestamp, COALESCE(c.name, 'General') AS category,
               (SELECT COUNT(*) FROM likes WHERE post_id=p.id) AS likes,
               (SELECT COUNT(*) FROM dislikes WHERE post_id=p.id) AS dislikes,
               (SELECT COUNT(*) FROM comments WHERE post_id=p.id) AS comment_count
        FROM posts p
        LEFT JOIN categories c ON p.category_id = c.id
        WHERE p.author_id = %s
        ORDER BY p.id DESC
    """, (user_id,))
    posts = cursor.fetchall()

    bookmarks = []
    if session.get('user_id') == user_id:
        cursor.execute("""
            SELECT p.id, p.title, p.timestamp, u.name AS author, COALESCE(c.name, 'General') AS category
            FROM bookmarks b
            JOIN posts p ON b.post_id = p.id
            JOIN users u ON p.author_id = u.id
            LEFT JOIN categories c ON p.category_id = c.id
            WHERE b.user_id = %s
            ORDER BY b.created_at DESC
        """, (user_id,))
        bookmarks = cursor.fetchall()

    cursor.close()
    return render_template(
        'profile.html',
        profile=profile,
        karma=karma,
        badge=get_karma_badge(karma),
        posts=posts,
        bookmarks=bookmarks
    )


@app.route('/notifications')
def notifications():
    if 'user_id' not in session:
        return redirect(url_for('sign_in'))

    user_id = session['user_id']
    cursor = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
    cursor.execute("""
        SELECT id, post_id, message, is_read, created_at
        FROM notifications
        WHERE user_id = %s
        ORDER BY id DESC
        LIMIT 30
    """, (user_id,))
    items = cursor.fetchall()
    cursor.execute("UPDATE notifications SET is_read = 1 WHERE user_id = %s AND is_read = 0", (user_id,))
    mysql.connection.commit()
    cursor.close()
    return render_template('notifications.html', notifications=items)


@app.route('/contact', methods=['POST'])
def contact():
    name = request.form.get('name', '').strip()[:100]
    email = request.form.get('email', '').strip()[:100]
    message = request.form.get('message', '').strip()
    if message:
        cursor = mysql.connection.cursor()
        cursor.execute(
            "INSERT INTO contact_messages (name, email, message) VALUES (%s, %s, %s)",
            (name, email, message)
        )
        mysql.connection.commit()
        cursor.close()
    return redirect(url_for('index', contacted=1))


@app.route('/logout')
def logout():
    session.clear()
    return redirect('/index')


if __name__ == "__main__":
    app.run(debug=os.getenv('DEBUG', 'False').lower() == 'true')
