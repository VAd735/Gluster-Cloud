
import os, uuid, hashlib, sqlite3, shutil
import mimetypes
from datetime import datetime, timezone
from flask import Flask, request, jsonify, render_template, send_from_directory, abort

STORAGE_DIR = "/mnt/gv0-host/uploads"
DB_PATH = os.path.join(os.path.dirname(__file__), "cloud_storage.db")

app = Flask(__name__)

@app.errorhandler(503)
def service_unavailable(error):
    return jsonify({"error": "GlusterFS volume /mnt/gv0-host is unavailable"}), 503

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS file_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                version INTEGER NOT NULL,
                stored_name TEXT NOT NULL UNIQUE,
                size_bytes INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                uploaded_at TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );
        """)

def save_to_gluster(file_storage):
    if not os.path.ismount("/mnt/gv0-host"):
        abort(503, description = "GlusterFS volume /mnt/gv0-host is not mounted")

    stored_name = f"{uuid.uuid4().hex}_{os.path.basename(file_storage.filename)}"
    filepath = os.path.join(STORAGE_DIR, stored_name)
    file_storage.save(filepath)

    sha256 = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha256.update(chunk)
    return stored_name, os.path.getsize(filepath), sha256.hexdigest()

@app.route("/")
def index():
    return render_template("index.html")

def _fmt_bytes(n):
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if n < 1024:
            return f"{n:.1f} {unit}" if unit != "Б" else f"{n} {unit}"
        n /= 1024
    return f"{n:.1f} ПБ"

@app.route("/api/meta", methods = ["GET"])
def meta():
    target = "/mnt/gv0-host" if os.path.exists("/mnt/gv0-host") else STORAGE_DIR
    usage = shutil.disk_usage(target)
    return jsonify({
        "disk": {
            "total_human": _fmt_bytes(usage.total),
            "used_human": _fmt_bytes(usage.used),
            "percent": round(usage.used / usage.total * 100, 1) if usage.total else 0,
        },
        "devices": [
            {"name": "Acer-Fedora", "ip": "100.96.86.85"},
            {"name": "oppo-reno13-fs-5g", "ip": "100.85.10.41"},
            {"name": "gluster-node-1", "ip": "192.168.122.11"},
            {"name": "gluster-node-2", "ip": "192.168.122.12"},
            {"name": "gluster-node-3", "ip": "192.168.122.13"},
        ],
    })

@app.route("/api/files", methods = ["GET"])
def list_files():
    with get_db() as conn:
        docs = conn.execute("SELECT id, name, created_at FROM documents ORDER BY id DESC").fetchall()
        result = []
        for d in docs:
            versions = conn.execute(
                "SELECT id, version, size_bytes, sha256, uploaded_at FROM file_versions WHERE document_id = ? ORDER BY version DESC",
                (d["id"],)
            ).fetchall()
            result.append({
                "id": d["id"],
                "name": d["name"],
                "created_at": d["created_at"],
                "versions": [dict(v) for v in versions]
            })
    return jsonify(result)

@app.route("/api/upload", methods = ["POST"])
def upload_new():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "Файл не обрано"}), 400
    stored_name, size_bytes, digest = save_to_gluster(f)
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        cur = conn.execute("INSERT INTO documents (name, created_at) VALUES (?, ?)", (f.filename, now))
        doc_id = cur.lastrowid
        conn.execute(
            "INSERT INTO file_versions (document_id, version, stored_name, size_bytes, sha256, uploaded_at) VALUES (?, 1, ?, ?, ?, ?)",
            (doc_id, stored_name, size_bytes, digest, now)
        )
    return jsonify({"id": doc_id, "name": f.filename, "version": 1}), 201

@app.route("/api/files/<int:doc_id>/version", methods = ["POST"])
def upload_version(doc_id):
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "Файл не обрано"}), 400
    with get_db() as conn:
        doc = conn.execute("SELECT id FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if not doc:
            abort(404)
        last_v = conn.execute("SELECT MAX(version) FROM file_versions WHERE document_id = ?", (doc_id,)).fetchone()[0] or 0
        next_v = last_v + 1
        stored_name, size_bytes, digest = save_to_gluster(f)
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO file_versions (document_id, version, stored_name, size_bytes, sha256, uploaded_at) VALUES (?, ?, ?, ?, ?, ?)",
            (doc_id, next_v, stored_name, size_bytes, digest, now)
        )
    return jsonify({"id": doc_id, "version": next_v}), 201

@app.route("/api/download/<int:version_id>", methods = ["GET"])
def download(version_id):
    with get_db() as conn:
        row = conn.execute("""
            SELECT v.stored_name, d.name, v.version
            FROM file_versions v JOIN documents d ON d.id = v.document_id
            WHERE v.id = ?
        """, (version_id,)).fetchone()
    if not row:
        abort(404)
    return send_from_directory(STORAGE_DIR, row["stored_name"], as_attachment = True, download_name = f"v{row['version']}_{row['name']}")

@app.route("/api/view/<int:version_id>", methods = ["GET"])
def view_file(version_id):
    with get_db() as conn:
        row = conn.execute("""
            SELECT v.stored_name, d.name
            FROM file_versions v JOIN documents d ON d.id = v.document_id
            WHERE v.id = ?
        """, (version_id,)).fetchone()
    if not row:
        abort(404)

    content_type = mimetypes.guess_type(row["name"])[0] or "application/octet-stream"
    inline_types = (
        content_type.startswith(("image/", "audio/", "video/"))
        and content_type != "image/svg+xml"
    ) or content_type in {
        "application/pdf",
        "text/plain",
        "text/csv",
        "application/json",
    }
    response = send_from_directory(
        STORAGE_DIR,
        row["stored_name"],
        as_attachment = not inline_types,
        download_name = row["name"],
        mimetype = content_type,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response

@app.route("/api/files/<int:doc_id>", methods = ["DELETE"])
def delete_doc(doc_id):
    if not os.path.ismount("/mnt/gv0-host"):
        abort(503, description = "GlusterFS volume /mnt/gv0-host is not mounted")

    with get_db() as conn:
        rows = conn.execute("SELECT stored_name FROM file_versions WHERE document_id = ?", (doc_id,)).fetchall()
        if not rows:
            exists = conn.execute("SELECT 1 FROM documents WHERE id = ?", (doc_id,)).fetchone()
            if not exists:
                abort(404)

        for r in rows:
            path = os.path.join(STORAGE_DIR, os.path.basename(r["stored_name"]))
            if os.path.exists(path):
                os.remove(path)
        conn.execute("DELETE FROM file_versions WHERE document_id = ?", (doc_id,))
        conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
    return jsonify({"deleted": doc_id})

if __name__ == "__main__":
    os.makedirs(STORAGE_DIR, exist_ok = True)
    init_db()
    app.run(host = "0.0.0.0", port = 5000, debug = True)
