"""Library Management System - Flask + SQLite."""
import os
import secrets
import sqlite3
import uuid
from datetime import date, timedelta
from functools import wraps

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

BASE = os.path.dirname(os.path.abspath(__file__))
FINE_PER_DAY = 5          # rupees
LOAN_DAYS = 14
ALLOWED = {"pdf", "doc", "docx", "ppt", "pptx", "txt", "zip"}

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(16),
    DATABASE=os.path.join(BASE, "library.db"),
    UPLOAD_FOLDER=os.path.join(BASE, "uploads"),
    MAX_CONTENT_LENGTH=10 * 1024 * 1024,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'student');
CREATE TABLE IF NOT EXISTS books(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL,
  isbn TEXT, category TEXT, description TEXT,
  total INTEGER NOT NULL CHECK(total >= 0),
  deleted INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS loans(
  id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL REFERENCES books(id),
  user_id INTEGER NOT NULL REFERENCES users(id),
  issue_date TEXT NOT NULL, due_date TEXT NOT NULL, return_date TEXT,
  fine INTEGER NOT NULL DEFAULT 0, paid INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS materials(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, year INTEGER NOT NULL,
  semester INTEGER NOT NULL, filename TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, name TEXT, email TEXT, message TEXT);
"""

SAMPLE_BOOKS = [
    ("Database System Concepts", "Silberschatz", "9780078022159", "CSE", "Core DBMS textbook.", 4),
    ("Introduction to Algorithms", "Cormen", "9780262033848", "CSE", "Algorithms reference.", 3),
    ("Computer Networks", "Tanenbaum", "9780132126953", "CSE", "Networking fundamentals.", 2),
    ("Software Engineering", "Sommerville", "9780133943030", "CSE", "SE processes and practice.", 5),
]


def db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn:
        conn.close()


def query(sql, args=()):
    return db().execute(sql, args).fetchall()


def one(sql, args=()):
    return db().execute(sql, args).fetchone()


def run(sql, args=()):
    db().execute(sql, args)
    db().commit()


def init_db():
    with app.app_context():
        os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
        db().executescript(SCHEMA)
        if not one("SELECT 1 FROM users WHERE role='admin'"):
            run("INSERT INTO users(name,username,password,role) VALUES(?,?,?,'admin')",
                ("Librarian", "admin",
                 generate_password_hash(os.environ.get("ADMIN_PASSWORD", "admin123"))))
        if not one("SELECT 1 FROM books"):
            db().executemany("INSERT INTO books(title,author,isbn,category,description,total)"
                             " VALUES(?,?,?,?,?,?)", SAMPLE_BOOKS)
            db().commit()


def late_fine(due, returned=None):
    end = date.fromisoformat(returned) if returned else date.today()
    return max((end - date.fromisoformat(due)).days, 0) * FINE_PER_DAY


def available(book_id):
    return one("SELECT total - (SELECT COUNT(*) FROM loans WHERE book_id=books.id"
               " AND return_date IS NULL) AS n FROM books WHERE id=?", (book_id,))["n"]


def with_fines(rows):
    """While a book is out, the fine grows daily; after return it is stored."""
    result = []
    for row in rows:
        item = dict(row)
        if not item["return_date"]:
            item["fine"] += late_fine(item["due_date"])
        result.append(item)
    return result


LOANS_SQL = ("SELECT loans.*, books.title, users.name, users.username FROM loans"
             " JOIN books ON books.id=book_id JOIN users ON users.id=user_id")


def login_required(role=None):
    def deco(view):
        @wraps(view)
        def wrapped(*a, **kw):
            if not g.user:
                flash("Please log in first.")
                return redirect(url_for("login"))
            if role and g.user["role"] != role:
                abort(403)
            return view(*a, **kw)
        return wrapped
    return deco


@app.before_request
def load_user_and_check_csrf():
    g.user = one("SELECT * FROM users WHERE id=?", (session.get("uid"),))
    if request.method == "POST":
        token = session.get("csrf")
        if not token or request.form.get("csrf") != token:
            abort(400, "Form expired. Go back, refresh and try again.")


@app.context_processor
def inject_csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return {"csrf": session["csrf"]}


# ---------- public ----------
@app.route("/")
def index():
    q = request.args.get("q", "").strip()
    like = f"%{q}%"
    books = query("SELECT * FROM books WHERE deleted=0 AND (title LIKE ? OR author LIKE ?"
                  " OR isbn LIKE ? OR category LIKE ?) ORDER BY title", (like,) * 4)
    return render_template("index.html", books=books, q=q, available=available)


@app.route("/book/<int:book_id>")
def book(book_id):
    item = one("SELECT * FROM books WHERE id=? AND deleted=0", (book_id,)) or abort(404)
    return render_template("book.html", b=item, n=available(book_id))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form["name"].strip()
        username = request.form["username"].strip()
        password = request.form["password"]
        if not name or not username or len(password) < 6:
            flash("Fill every field. Password needs 6+ characters.")
        elif one("SELECT 1 FROM users WHERE username=?", (username,)):
            flash("That username is taken.")
        else:
            run("INSERT INTO users(name,username,password) VALUES(?,?,?)",
                (name, username, generate_password_hash(password)))
            flash("Registered. Please log in.")
            return redirect(url_for("login"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user = one("SELECT * FROM users WHERE username=?", (request.form["username"].strip(),))
        if user and check_password_hash(user["password"], request.form["password"]):
            session.clear()
            session["uid"] = user["id"]
            return redirect(url_for("admin" if user["role"] == "admin" else "history"))
        flash("Wrong username or password.")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/contact", methods=["GET", "POST"])
def contact():
    if request.method == "POST":
        f = request.form
        run("INSERT INTO messages(name,email,message) VALUES(?,?,?)",
            (f["name"], f["email"], f["message"]))
        flash("Message sent to the librarian.")
        return redirect(url_for("contact"))
    return render_template("contact.html")


# ---------- student ----------
@app.route("/history")
@login_required()
def history():
    loans = with_fines(query(LOANS_SQL + " WHERE user_id=? ORDER BY loans.id DESC", (g.user["id"],)))
    due = sum(l["fine"] for l in loans if not l["paid"])
    return render_template("history.html", loans=loans, due=due)


@app.route("/materials")
@login_required()
def materials():
    year = request.args.get("year", type=int)
    sem = request.args.get("semester", type=int)
    items = query("SELECT * FROM materials WHERE (? IS NULL OR year=?) AND"
                  " (? IS NULL OR semester=?) ORDER BY year, semester, title",
                  (year, year, sem, sem))
    return render_template("materials.html", items=items, year=year, sem=sem)


@app.route("/materials/<int:mid>/file")
@login_required()
def material_file(mid):
    m = one("SELECT * FROM materials WHERE id=?", (mid,)) or abort(404)
    return send_from_directory(app.config["UPLOAD_FOLDER"], m["filename"], as_attachment=True)


# ---------- admin ----------
@app.route("/admin")
@login_required("admin")
def admin():
    return render_template(
        "admin.html", available=available,
        books=query("SELECT * FROM books WHERE deleted=0 ORDER BY title"),
        users=query("SELECT * FROM users WHERE role='student' ORDER BY name"),
        loans=with_fines(query(LOANS_SQL + " ORDER BY loans.id DESC")),
        messages=query("SELECT * FROM messages ORDER BY id DESC"))


@app.route("/admin/book", methods=["GET", "POST"])
@app.route("/admin/book/<int:book_id>", methods=["GET", "POST"])
@login_required("admin")
def edit_book(book_id=None):
    item = None
    if book_id:
        item = one("SELECT * FROM books WHERE id=? AND deleted=0", (book_id,)) or abort(404)
    if request.method == "POST":
        f = request.form
        total = f.get("total", type=int)
        out = item["total"] - available(book_id) if item else 0
        if not f["title"].strip() or not f["author"].strip() or total is None or total < out:
            flash(f"Title and author are required; copies cannot be below {out}.")
        else:
            values = (f["title"].strip(), f["author"].strip(), f["isbn"], f["category"],
                      f["description"], total)
            if item:
                run("UPDATE books SET title=?,author=?,isbn=?,category=?,description=?,total=?"
                    " WHERE id=?", values + (book_id,))
            else:
                run("INSERT INTO books(title,author,isbn,category,description,total)"
                    " VALUES(?,?,?,?,?,?)", values)
            flash("Book saved.")
            return redirect(url_for("admin"))
    return render_template("book_form.html", b=item)


@app.route("/admin/book/<int:book_id>/delete", methods=["POST"])
@login_required("admin")
def delete_book(book_id):
    if one("SELECT 1 FROM loans WHERE book_id=? AND return_date IS NULL", (book_id,)):
        flash("Cannot delete: a copy is still issued.")
    else:
        run("UPDATE books SET deleted=1 WHERE id=?", (book_id,))  # keeps history
        flash("Book deleted.")
    return redirect(url_for("admin"))


@app.route("/admin/issue", methods=["POST"])
@login_required("admin")
def issue():
    book_id = request.form.get("book_id", type=int)
    user_id = request.form.get("user_id", type=int)
    if not one("SELECT 1 FROM books WHERE id=? AND deleted=0", (book_id,)) or \
       not one("SELECT 1 FROM users WHERE id=? AND role='student'", (user_id,)):
        flash("Choose a student and a book.")
    elif available(book_id) < 1:
        flash("No copies available.")
    else:
        today = date.today()
        run("INSERT INTO loans(book_id,user_id,issue_date,due_date) VALUES(?,?,?,?)",
            (book_id, user_id, today.isoformat(),
             (today + timedelta(days=LOAN_DAYS)).isoformat()))
        flash("Book issued.")
    return redirect(url_for("admin"))


@app.route("/admin/loan/<int:loan_id>/<action>", methods=["POST"])
@login_required("admin")
def loan_action(loan_id, action):
    loan = one("SELECT * FROM loans WHERE id=?", (loan_id,)) or abort(404)
    if action == "return" and not loan["return_date"]:
        run("UPDATE loans SET return_date=?, fine=fine+?, paid=0 WHERE id=?",
            (date.today().isoformat(), late_fine(loan["due_date"]), loan_id))
        flash("Book returned.")
    elif action == "fine":      # extra fine, e.g. damaged or lost book
        amount = request.form.get("amount", type=int)
        if amount and amount > 0:
            run("UPDATE loans SET fine=fine+?, paid=0 WHERE id=?", (amount, loan_id))
            flash("Fine added.")
        else:
            flash("Enter a positive amount.")
    elif action == "paid" and loan["return_date"]:
        run("UPDATE loans SET paid=1 WHERE id=?", (loan_id,))
        flash("Fine marked as paid.")
    return redirect(url_for("admin"))


@app.route("/admin/material", methods=["GET", "POST"])
@app.route("/admin/material/<int:mid>", methods=["GET", "POST"])
@login_required("admin")
def edit_material(mid=None):
    item = None
    if mid:
        item = one("SELECT * FROM materials WHERE id=?", (mid,)) or abort(404)
    if request.method == "POST":
        title = request.form["title"].strip()
        year = request.form.get("year", type=int)
        sem = request.form.get("semester", type=int)
        upload = request.files.get("file")
        filename = item["filename"] if item else None
        ok = bool(title) and year in range(1, 5) and sem in range(1, 9)
        if ok and upload and upload.filename:
            safe = secure_filename(upload.filename)
            if "." in safe and safe.rsplit(".", 1)[1].lower() in ALLOWED:
                filename = f"{uuid.uuid4().hex}_{safe}"
                upload.save(os.path.join(app.config["UPLOAD_FOLDER"], filename))
            else:
                ok = False
        if ok and filename:
            if item:
                run("UPDATE materials SET title=?,year=?,semester=?,filename=? WHERE id=?",
                    (title, year, sem, filename, mid))
            else:
                run("INSERT INTO materials(title,year,semester,filename) VALUES(?,?,?,?)",
                    (title, year, sem, filename))
            flash("Material saved.")
            return redirect(url_for("materials"))
        flash("Give a title, year, semester and an allowed file (pdf, doc, ppt, txt, zip).")
    return render_template("material_form.html", m=item)


init_db()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
