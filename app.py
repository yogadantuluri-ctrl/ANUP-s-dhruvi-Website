import hmac
import os
import re
import secrets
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
from flask import (Flask, abort, flash, redirect, render_template, request,
                   send_file, session, url_for)
from lxml.etree import XMLSyntaxError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import ServiceUnavailable
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from documents import MAX_TEXT, article_structure, extract
from persistence import ARTICLE_ORDER, BOOKMARK_ORDER, USING_POSTGRES, engine, initialize, query
from source_storage import SourceUnavailable, SupabaseSources

SITE_NAME = "Dr Anup Kumar Sharma"
if os.environ.get("FIELDNOTES_REQUIRE_CLOUD_STORAGE") == "1" and not USING_POSTGRES:
    sys.exit("Set FIELDNOTES_DATABASE_URL before deploying with cloud storage.")
source_storage = SupabaseSources() if USING_POSTGRES else None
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


def clean_sources():
    for row in query("SELECT article FROM storage_cleanup LIMIT 4", many=True):
        try:
            source_storage.delete(row["article"])
        except SourceUnavailable:
            return False
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM storage_cleanup WHERE article=:id"), {"id": row["article"]})
    return True


def queue_failed_upload(article_id):
    try:
        with engine.begin() as connection:
            connection.execute(text("""
                INSERT INTO storage_cleanup (article)
                SELECT :id WHERE NOT EXISTS (SELECT 1 FROM articles WHERE id=:id)
                ON CONFLICT DO NOTHING
            """), {"id": article_id})
        clean_sources()
    except SQLAlchemyError:
        app.logger.warning("Could not queue storage cleanup for unpublished upload %s.", article_id)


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
    article = query("""
        SELECT id,title,author,kind,topic,description,body,status,published,sample,source_name
        FROM articles WHERE id=:id
    """, {"id": article_id})
    if not article or (article["status"] != "published" and not private):
        abort(404)
    return article


@app.get("/")
def library():
    search = request.args.get("q", "").strip()[:160]
    selected = request.args.get("kind", "")
    if selected not in KINDS:
        selected = ""
    articles = query(f"""
        SELECT id,title,author,kind,topic,description,published,sample
        FROM articles WHERE status='published'
        ORDER BY sample, published DESC NULLS LAST, {ARTICLE_ORDER} DESC
    """, many=True)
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
    saved = email and query(
        "SELECT 1 FROM bookmarks WHERE email=:email AND article=:id", {"email": email, "id": article_id}
    )
    return render_template("article.html", article=article, blocks=blocks, headings=headings,
                           saved=saved, minutes=max(1, round(len(article["body"].split()) / 225)))


@app.get("/articles/<article_id>/source")
def download(article_id):
    article = article_or_404(article_id, session.get("admin", False))
    if not article["source_name"]:
        abort(404)
    if source_storage:
        blob = source_storage.download(article_id)
    else:
        source = query("SELECT source FROM articles WHERE id=:id", {"id": article_id})
        if not source or source["source"] is None:
            abort(404)
        blob = source["source"]
    response = send_file(BytesIO(blob), as_attachment=True, download_name=article["source_name"],
                         mimetype="application/octet-stream")
    if article["status"] == "draft":
        response.cache_control.private = True
        response.cache_control.no_store = True
    return response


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
                with engine.begin() as connection:
                    registered = connection.execute(text("""
                        INSERT INTO readers VALUES (:email,:password) ON CONFLICT (email) DO NOTHING
                    """), {"email": email, "password": generate_password_hash(password)}).rowcount
                if registered:
                    session.clear()
                    session["reader"] = email
                    return redirect(url_for("reader", article_id=article_id) if article_id else url_for("account"))
                flash("This email already has an account. Sign in to continue.", "error")
        else:
            record = query("SELECT password FROM readers WHERE email=:email", {"email": email})
            if record and check_password_hash(record["password"], password):
                session.clear()
                session["reader"] = email
                return redirect(url_for("reader", article_id=article_id) if article_id else url_for("account"))
            flash("The email or password is incorrect.", "error")
    email = session.get("reader")
    articles = query(f"""
        SELECT id,title,author,kind,topic,description,published,sample
        FROM articles JOIN bookmarks ON id=article
        WHERE email=:email AND status='published' ORDER BY {BOOKMARK_ORDER} DESC
    """, {"email": email}, many=True) if email else []
    return render_template("account.html", articles=articles, return_article=article_id)


@app.post("/articles/<article_id>/bookmark")
def bookmark(article_id):
    article_or_404(article_id)
    email = session.get("reader")
    if not email:
        return redirect(url_for("account", article=article_id))
    params = {"email": email, "id": article_id}
    with engine.begin() as connection:
        if request.form.get("action") == "remove":
            connection.execute(text("DELETE FROM bookmarks WHERE email=:email AND article=:id"), params)
        else:
            connection.execute(text("""
                INSERT INTO bookmarks (email, article)
                SELECT :email, id FROM articles WHERE id=:id AND status='published'
                ON CONFLICT (email, article) DO NOTHING
            """), params)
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
    if source_storage:
        clean_sources()
    articles = query(f"""
        SELECT id,title,status,sample FROM articles ORDER BY sample, {ARTICLE_ORDER} DESC
    """, many=True)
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
    try:
        with engine.begin() as connection:
            connection.execute(text("""
                INSERT INTO articles
                (id,title,author,kind,topic,description,body,source_name,source,status)
                VALUES (:id,:title,:author,'Research paper','','',:body,:name,:source,'draft')
            """), {"id": article_id, "title": title[:240], "author": author[:160],
                   "body": body, "name": name, "source": None if source_storage else blob})
            if source_storage:
                source_storage.upload(article_id, blob)
    except (SourceUnavailable, SQLAlchemyError):
        if source_storage:
            queue_failed_upload(article_id)
        flash("The draft could not be saved. Please try the upload again.", "error")
        return redirect(url_for("admin"))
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
        with engine.begin() as connection:
            updated = connection.execute(text("""
                UPDATE articles SET title=:title,author=:author,kind=:kind,topic=:topic,
                description=:description,body=:body,status=:status,published=:published WHERE id=:id
            """), form | {"id": article_id, "status": status, "published": published})
        if not updated.rowcount:
            abort(404)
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
    with engine.begin() as connection:
        params = {"id": article_id}
        connection.execute(text("DELETE FROM bookmarks WHERE article=:id"), params)
        deleted = connection.execute(text("DELETE FROM articles WHERE id=:id RETURNING source_name"),
                                     params).mappings().first()
        if not deleted:
            abort(404)
        if source_storage and deleted["source_name"]:
            connection.execute(text("INSERT INTO storage_cleanup VALUES (:id) ON CONFLICT DO NOTHING"), params)
    if source_storage and not clean_sources():
        flash("Article deleted. The original file will be removed when storage is available.", "success")
    else:
        flash("Article deleted.", "success")
    return redirect(url_for("admin"))


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(503)
def handle_error(error):
    message = "Choose a document that is 25 MB or smaller." if error.code == 413 else error.description
    return render_template("error.html", error=error, message=message), error.code


@app.errorhandler(SQLAlchemyError)
@app.errorhandler(SourceUnavailable)
def handle_storage_error(error):
    app.logger.warning("Persistent storage request failed (%s).", type(error).__name__)
    return handle_error(ServiceUnavailable("The library's storage is temporarily unavailable. Please try again."))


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
    if source_storage:
        source_storage.check()
    port = int(os.environ.get("FIELDNOTES_PORT") or os.environ.get("PORT") or 8000)
    print(f"{SITE_NAME} is running at http://127.0.0.1:{port}", flush=True)
    serve(app, host=host, port=port, max_request_body_size=26 * 1024 * 1024)
