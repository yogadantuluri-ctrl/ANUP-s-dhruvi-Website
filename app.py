import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import uuid
from datetime import date
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile

local_packages = Path(__file__).resolve().parent / ".deps"
if local_packages.is_dir():
    sys.path.insert(0, str(local_packages))

import pymupdf
from docx.opc.exceptions import PackageNotFoundError
from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_file, session, url_for)
from lxml.etree import XMLSyntaxError
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from documents import MAX_TEXT, article_structure, extract

ROOT = Path(__file__).resolve().parent
SITE_NAME = "Dr Anup Kumar Sharma"
DATA = Path(os.environ.get("FIELDNOTES_DATA", ROOT / "data"))
DATA.mkdir(parents=True, exist_ok=True)
ADMIN_EMAIL = os.environ.get("FIELDNOTES_ADMIN_EMAIL", "").strip().casefold()
ADMIN_PASSWORD = os.environ.get("FIELDNOTES_ADMIN_PASSWORD")
KINDS = ("Research paper", "Thesis", "Working paper", "Review", "Other")
app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("FIELDNOTES_SECRET") or secrets.token_hex(32),
    MAX_CONTENT_LENGTH=26 * 1024 * 1024,
    MAX_FORM_MEMORY_SIZE=MAX_TEXT * 5,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("FIELDNOTES_HTTPS") == "1",
)


def db():
    if "database" not in g:
        g.database = sqlite3.connect(DATA / "library.sqlite3", timeout=15)
        g.database.row_factory = sqlite3.Row
        g.database.execute("PRAGMA foreign_keys=ON")
    return g.database


@app.teardown_appcontext
def close_database(error):
    connection = g.pop("database", None)
    if connection:
        connection.close()


def initialize():
    with app.app_context(), db() as connection:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS articles (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL,
                kind TEXT NOT NULL, topic TEXT NOT NULL, description TEXT NOT NULL,
                body TEXT NOT NULL, source_name TEXT, source BLOB,
                status TEXT NOT NULL CHECK (status IN ('draft','published')),
                published TEXT, sample INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS readers (
                email TEXT PRIMARY KEY, password TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS bookmarks (
                email TEXT REFERENCES readers(email), article TEXT REFERENCES articles(id),
                PRIMARY KEY (email, article)
            );
            CREATE TABLE IF NOT EXISTS library_settings (
                key TEXT PRIMARY KEY
            );
        """)
        if os.environ.get("FIELDNOTES_SAMPLES", "1") == "1" and connection.execute(
            "INSERT OR IGNORE INTO library_settings VALUES ('samples_initialized')"
        ).rowcount:
            for item in json.loads((ROOT / "samples.json").read_text(encoding="utf-8")):
                connection.execute("""
                    INSERT OR IGNORE INTO articles
                    (id,title,author,kind,topic,description,body,status,published,sample)
                    VALUES (:id,:title,:author,:kind,:topic,:description,:body,'published',NULL,1)
                """, item)


@app.before_request
def verify_post():
    if request.method == "POST":
        token = session.get("csrf", "")
        supplied = request.form.get("csrf", "")
        if not token or not hmac.compare_digest(token.encode(), supplied.encode()):
            abort(400, "This form expired. Go back, reload the page, and try again.")


@app.context_processor
def template_context():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(24)
    return {"csrf": session["csrf"], "kinds": KINDS, "site_name": SITE_NAME}


@app.after_request
def response_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'; object-src 'none'"
    )
    return response


def article_or_404(article_id, private=False):
    article = db().execute("""
        SELECT id,title,author,kind,topic,description,body,status,published,sample,source_name
        FROM articles WHERE id=?
    """, (article_id,)).fetchone()
    if not article or (article["status"] != "published" and not private):
        abort(404)
    return article


@app.get("/")
def library():
    search = request.args.get("q", "").strip()[:160]
    selected = request.args.get("kind", "")
    if selected not in KINDS:
        selected = ""
    articles = db().execute("""
        SELECT id,title,author,kind,topic,description,published,sample
        FROM articles WHERE status='published' ORDER BY sample, published DESC, rowid DESC
    """).fetchall()
    filtered = [
        item for item in articles
        if (not selected or item["kind"] == selected)
        and all(term in " ".join(item[field] for field in
                ("title", "author", "kind", "topic", "description")).casefold()
                for term in search.casefold().split())
    ]
    available = [kind for kind in KINDS if any(item["kind"] == kind for item in articles)]
    return render_template("library.html", articles=filtered, search=search,
                           selected=selected, available=available)


@app.get("/about")
def about():
    return render_template("about.html")


@app.get("/articles/<article_id>")
def reader(article_id):
    article = article_or_404(article_id, session.get("admin", False))
    blocks, headings = article_structure(article["body"])
    email = session.get("reader")
    saved = email and db().execute(
        "SELECT 1 FROM bookmarks WHERE email=? AND article=?", (email, article_id)
    ).fetchone()
    return render_template("article.html", article=article, blocks=blocks, headings=headings,
                           saved=saved, minutes=max(1, round(len(article["body"].split()) / 225)))


@app.get("/articles/<article_id>/source")
def download(article_id):
    article = article_or_404(article_id, session.get("admin", False))
    if not article["source_name"]:
        abort(404)
    source = db().execute("SELECT source FROM articles WHERE id=?", (article_id,)).fetchone()
    if not source:
        abort(404)
    return send_file(BytesIO(source["source"]), as_attachment=True, download_name=article["source_name"],
                     mimetype="application/octet-stream")


@app.route("/account", methods=["GET", "POST"])
def account():
    article_id = request.values.get("article", "")
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(password) > 128:
            flash("Enter a valid email and a password of up to 128 characters.", "error")
        elif request.form.get("action") == "register":
            if len(password) < 10:
                flash("Use at least 10 characters for your password.", "error")
            else:
                try:
                    with db() as connection:
                        connection.execute("INSERT INTO readers VALUES (?,?)",
                                           (email, generate_password_hash(password)))
                    session.clear()
                    session["reader"] = email
                    return redirect(url_for("reader", article_id=article_id) if article_id else url_for("account"))
                except sqlite3.IntegrityError:
                    flash("This email already has an account. Sign in to continue.", "error")
        else:
            record = db().execute("SELECT password FROM readers WHERE email=?", (email,)).fetchone()
            if record and check_password_hash(record["password"], password):
                session.clear()
                session["reader"] = email
                return redirect(url_for("reader", article_id=article_id) if article_id else url_for("account"))
            flash("The email or password is incorrect.", "error")
    email = session.get("reader")
    articles = db().execute("""
        SELECT id,title,author,kind,topic,description,published,sample
        FROM articles JOIN bookmarks ON id=article
        WHERE email=? AND status='published' ORDER BY bookmarks.rowid DESC
    """, (email,)).fetchall() if email else []
    return render_template("account.html", articles=articles, return_article=article_id)


@app.post("/articles/<article_id>/bookmark")
def bookmark(article_id):
    article_or_404(article_id)
    email = session.get("reader")
    if not email:
        return redirect(url_for("account", article=article_id))
    with db() as connection:
        if request.form.get("action") == "remove":
            connection.execute("DELETE FROM bookmarks WHERE email=? AND article=?", (email, article_id))
        else:
            connection.execute("""
                INSERT OR IGNORE INTO bookmarks (email, article)
                SELECT ?, id FROM articles WHERE id=? AND status='published'
            """, (email, article_id))
    return redirect(url_for("reader", article_id=article_id))


@app.post("/sign-out")
def sign_out():
    session.clear()
    return redirect(url_for("library"))


@app.route("/admin", methods=["GET", "POST"])
def admin():
    if not session.get("admin"):
        if request.method == "POST":
            email = request.form.get("email", "").strip().casefold()
            password = request.form.get("password", "")
            if ADMIN_EMAIL and ADMIN_PASSWORD and len(email) <= 254 and len(password) <= 1024 and all((
                hmac.compare_digest(email.encode(), ADMIN_EMAIL.encode()),
                hmac.compare_digest(password.encode(), ADMIN_PASSWORD.encode()),
            )):
                session.clear()
                session["admin"] = True
                return redirect(url_for("admin"))
            flash("The admin email or password is incorrect.", "error")
        return render_template("admin.html", configured=bool(ADMIN_EMAIL and ADMIN_PASSWORD))
    articles = db().execute("""
        SELECT id,title,status,sample FROM articles ORDER BY sample, rowid DESC
    """).fetchall()
    return render_template("admin.html", articles=articles)


@app.post("/admin/import")
def import_document():
    if not session.get("admin"):
        abort(403)
    upload = request.files.get("document")
    name = secure_filename(upload.filename or "") if upload else ""
    if not name:
        flash("Choose a document to import.", "error")
        return redirect(url_for("admin"))
    blob = upload.stream.read(25 * 1024 * 1024 + 1)
    try:
        if len(blob) > 25 * 1024 * 1024:
            raise ValueError("Choose a file that is 25 MB or smaller.")
        title, author, body = extract(name, blob)
    except (UnicodeError, BadZipFile, PackageNotFoundError, pymupdf.FileDataError,
            XMLSyntaxError, KeyError, RuntimeError):
        flash("The file could not be read. Check its format or export a fresh copy.", "error")
        return redirect(url_for("admin"))
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("admin"))
    article_id = uuid.uuid4().hex
    with db() as connection:
        connection.execute("""
            INSERT INTO articles
            (id,title,author,kind,topic,description,body,source_name,source,status)
            VALUES (?,?,?,'Research paper','','',?,?,?,'draft')
        """, (article_id, title[:240], author[:160], body, name, blob))
    return redirect(url_for("edit", article_id=article_id))


@app.route("/admin/articles/<article_id>", methods=["GET", "POST"])
def edit(article_id):
    if not session.get("admin"):
        abort(403)
    article = article_or_404(article_id, private=True)
    if article["sample"]:
        abort(404)
    if request.method == "POST":
        form = {field: request.form.get(field, "").strip()
                for field in ("title", "author", "kind", "topic", "description", "body")}
        action = request.form.get("action")
        status = "published" if action == "publish" else article["status"]
        if action == "unpublish":
            status = "draft"
        valid = (form["title"] and form["body"] and form["kind"] in KINDS and
                 all(len(form[field]) <= limit for field, limit in
                     (("title", 240), ("author", 160), ("topic", 80),
                      ("description", 400), ("body", MAX_TEXT))))
        if not valid:
            flash("Check the title, document type, text, and field lengths.", "error")
            return render_template("edit.html", article=dict(article) | form), 400
        published = (article["published"] or date.today().isoformat()) if status == "published" else None
        with db() as connection:
            connection.execute("""
                UPDATE articles SET title=:title,author=:author,kind=:kind,topic=:topic,
                description=:description,body=:body,status=:status,published=:published WHERE id=:id
            """, form | {"id": article_id, "status": status, "published": published})
        flash({"publish": "Article published to the library.", "unpublish": "Article returned to drafts."}
              .get(action, "Changes saved."), "success")
        target = "reader" if action in ("publish", "preview") else "edit"
        return redirect(url_for(target, article_id=article_id))
    return render_template("edit.html", article=article)


@app.route("/admin/articles/<article_id>/delete", methods=["GET", "POST"])
def delete_article(article_id):
    if not session.get("admin"):
        abort(403)
    if request.method == "GET":
        return render_template("delete.html", article=article_or_404(article_id, private=True))
    with db() as connection:
        connection.execute("DELETE FROM bookmarks WHERE article=?", (article_id,))
        deleted = connection.execute("DELETE FROM articles WHERE id=?", (article_id,))
    if not deleted.rowcount:
        abort(404)
    flash("Article deleted.", "success")
    return redirect(url_for("admin"))


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
def handle_error(error):
    message = "Choose a document that is 25 MB or smaller." if error.code == 413 else error.description
    return render_template("error.html", error=error, message=message), error.code


initialize()

if __name__ == "__main__":
    from waitress import serve

    host = os.environ.get("FIELDNOTES_HOST", "127.0.0.1")
    if host not in ("127.0.0.1", "::1", "localhost") and not (
        ADMIN_EMAIL and ADMIN_PASSWORD and os.environ.get("FIELDNOTES_SECRET")
    ):
        sys.exit("Set FIELDNOTES_ADMIN_EMAIL, FIELDNOTES_ADMIN_PASSWORD, and FIELDNOTES_SECRET before hosting the site.")
    ADMIN_EMAIL = ADMIN_EMAIL or "admin@fieldnotes.local"
    if not ADMIN_PASSWORD:
        ADMIN_PASSWORD = secrets.token_urlsafe(18)
        print(f"Local admin email: {ADMIN_EMAIL}", flush=True)
        print(f"Temporary admin password: {ADMIN_PASSWORD}", flush=True)
    port = int(os.environ.get("FIELDNOTES_PORT") or os.environ.get("PORT") or 8000)
    print(f"{SITE_NAME} is running at http://127.0.0.1:{port}", flush=True)
    serve(app, host=host, port=port, max_request_body_size=26 * 1024 * 1024)
