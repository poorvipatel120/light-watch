
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    send_from_directory
)

import sqlite3
import uuid
import os
import hmac

from pathlib import Path
from dotenv import load_dotenv
from werkzeug.utils import secure_filename
from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)


# --------------------------------------------------
# ENVIRONMENT CONFIGURATION
# --------------------------------------------------

load_dotenv()

app = Flask(__name__)

app.secret_key = os.getenv("FLASK_SECRET_KEY")

if not app.secret_key or app.secret_key == "replace_this_with_a_random_secret":
    raise RuntimeError(
        "Set a private FLASK_SECRET_KEY environment variable."
    )


# --------------------------------------------------
# DATABASE AND UPLOAD PATHS
# --------------------------------------------------

# Locally:
# Database: instance/lightwatch.db
# Uploads: uploads/

# On Render:
# Set LIGHTWATCH_DATA_DIR=/var/data
# Database: /var/data/lightwatch.db
# Uploads: /var/data/uploads/

persistent_data_dir = os.getenv("LIGHTWATCH_DATA_DIR")

if persistent_data_dir:

    DATA_FOLDER = Path(persistent_data_dir)

    DATABASE = DATA_FOLDER / "lightwatch.db"

    UPLOAD_FOLDER = DATA_FOLDER / "uploads"

else:

    DATABASE = Path(app.instance_path) / "lightwatch.db"

    UPLOAD_FOLDER = Path(app.root_path) / "uploads"


ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}

app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

DATABASE.parent.mkdir(parents=True, exist_ok=True)

UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------
# DATABASE CONNECTION
# --------------------------------------------------

def get_connection():

    connection = sqlite3.connect(DATABASE)

    connection.row_factory = sqlite3.Row

    return connection


# --------------------------------------------------
# FILE VALIDATION
# --------------------------------------------------

def allowed_file(filename):

    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
    )


# --------------------------------------------------
# DATABASE INITIALIZATION
# --------------------------------------------------

def init_db():

    with get_connection() as connection:

        connection.execute("""
            CREATE TABLE IF NOT EXISTS complaints (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                location TEXT NOT NULL,
                fault_type TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT DEFAULT 'Reported',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        existing_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(complaints)"
            )
        }

        new_columns = {
            "latitude": "REAL",
            "longitude": "REAL",
            "photo_filename": "TEXT",
            "worker_id": "INTEGER",
            "repair_notes": "TEXT",
            "repair_photo_filename": "TEXT",
            "rejection_reason": "TEXT"
        }

        for column, data_type in new_columns.items():

            if column not in existing_columns:

                connection.execute(
                    f"ALTER TABLE complaints ADD COLUMN {column} {data_type}"
                )

        connection.execute("""
            CREATE TABLE IF NOT EXISTS maintenance_workers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                phone TEXT UNIQUE NOT NULL,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)


# --------------------------------------------------
# LOGIN CHECKS
# --------------------------------------------------

def officer_required():

    return session.get("officer_logged_in") is True


def worker_required():

    return session.get("worker_logged_in") is True


# --------------------------------------------------
# PROTECTED PHOTO ACCESS
# --------------------------------------------------

@app.route("/uploads/<path:filename>")
def uploaded_file(filename):

    if not (officer_required() or worker_required()):

        return redirect(url_for("officer_login"))

    return send_from_directory(UPLOAD_FOLDER, filename)


# --------------------------------------------------
# HOME PAGE
# --------------------------------------------------

@app.route("/")
def home():

    return render_template("index.html")


# --------------------------------------------------
# RESIDENT REPORTS A STREETLIGHT FAULT
# --------------------------------------------------

@app.route("/report", methods=["GET", "POST"])
def report_fault():

    if request.method == "POST":

        name = request.form.get("name", "").strip()

        phone = request.form.get("phone", "").strip()

        location = request.form.get("location", "").strip()

        fault_type = request.form.get("fault_type", "").strip()

        description = request.form.get("description", "").strip()

        latitude_text = request.form.get("latitude", "").strip()

        longitude_text = request.form.get("longitude", "").strip()

        if not all([name, phone, location, fault_type, description]):

            return "Please fill in all required fields.", 400

        if not phone.isdigit() or len(phone) != 10:

            return "Please enter a valid 10-digit mobile number.", 400

        latitude = None

        longitude = None

        if latitude_text or longitude_text:

            try:

                if not latitude_text or not longitude_text:
                    raise ValueError

                latitude = float(latitude_text)

                longitude = float(longitude_text)

                if not (-90 <= latitude <= 90):
                    raise ValueError

                if not (-180 <= longitude <= 180):
                    raise ValueError

            except ValueError:

                return "Invalid GPS coordinates.", 400

        photo = request.files.get("photo")

        saved_filename = None

        if photo and photo.filename:

            if not allowed_file(photo.filename):

                return "Upload a JPG, JPEG, PNG or WEBP image.", 400

            safe_name = secure_filename(photo.filename)

            if not safe_name:

                return "Invalid photograph filename.", 400

            extension = Path(safe_name).suffix.lower()

            saved_filename = uuid.uuid4().hex + extension

            photo.save(UPLOAD_FOLDER / saved_filename)

        ticket_id = "LW-" + uuid.uuid4().hex[:8].upper()

        with get_connection() as connection:

            connection.execute("""
                INSERT INTO complaints (
                    ticket_id,
                    name,
                    phone,
                    location,
                    fault_type,
                    description,
                    latitude,
                    longitude,
                    photo_filename
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                ticket_id,
                name,
                phone,
                location,
                fault_type,
                description,
                latitude,
                longitude,
                saved_filename
            ))

        return render_template(
            "success.html",
            ticket_id=ticket_id
        )

    return render_template("report.html")


# --------------------------------------------------
# RESIDENT TRACKS COMPLAINT
# --------------------------------------------------

@app.route("/track", methods=["GET", "POST"])
def track_complaint():

    complaint = None

    error = None

    if request.method == "POST":

        ticket_id = request.form.get(
            "ticket_id", ""
        ).strip().upper()

        phone = request.form.get("phone", "").strip()

        with get_connection() as connection:

            complaint = connection.execute("""
                SELECT ticket_id, name, phone, location,
                       fault_type, status, created_at
                FROM complaints
                WHERE ticket_id = ? AND phone = ?
            """, (ticket_id, phone)).fetchone()

        if complaint is None:

            error = "No matching complaint found. Check your details."

    return render_template(
        "track.html",
        complaint=complaint,
        error=error
    )


# --------------------------------------------------
# OFFICER LOGIN
# --------------------------------------------------

@app.route("/officer/login", methods=["GET", "POST"])
def officer_login():

    if officer_required():

        return redirect(url_for("officer_dashboard"))

    error = None

    if request.method == "POST":

        username = request.form.get("username", "")

        password = request.form.get("password", "")

        correct_username = os.getenv("OFFICER_USERNAME", "")

        correct_password = os.getenv("OFFICER_PASSWORD", "")

        if (
            correct_username
            and correct_password
            and hmac.compare_digest(username, correct_username)
            and hmac.compare_digest(password, correct_password)
        ):

            session.clear()

            session["officer_logged_in"] = True

            return redirect(url_for("officer_dashboard"))

        error = "Incorrect username or password."

    return render_template(
        "officer_login.html",
        error=error
    )


# --------------------------------------------------
# WORKER LOGIN
# --------------------------------------------------

@app.route("/worker/login", methods=["GET", "POST"])
def worker_login():

    if worker_required():

        return redirect(url_for("worker_dashboard"))

    error = None

    if request.method == "POST":

        username = request.form.get("username", "").strip()

        password = request.form.get("password", "")

        with get_connection() as connection:

            worker = connection.execute("""
                SELECT *
                FROM maintenance_workers
                WHERE username = ?
            """, (username,)).fetchone()

        if worker and check_password_hash(
            worker["password_hash"], password
        ):

            session.clear()

            session["worker_logged_in"] = True

            session["worker_id"] = worker["id"]

            session["worker_name"] = worker["name"]

            return redirect(url_for("worker_dashboard"))

        error = "Incorrect username or password."

    return render_template(
        "worker_login.html",
        error=error
    )


# --------------------------------------------------
# OFFICER DASHBOARD
# --------------------------------------------------

@app.route("/officer/dashboard")
def officer_dashboard():

    if not officer_required():

        return redirect(url_for("officer_login"))

    with get_connection() as connection:

        complaints = connection.execute("""
            SELECT *
            FROM complaints
            ORDER BY created_at DESC
        """).fetchall()

        workers = connection.execute("""
            SELECT id, name, username
            FROM maintenance_workers
            ORDER BY name ASC
        """).fetchall()

        total = connection.execute(
            "SELECT COUNT(*) FROM complaints"
        ).fetchone()[0]

        reported = connection.execute(
            "SELECT COUNT(*) FROM complaints WHERE status = 'Reported'"
        ).fetchone()[0]

        assigned = connection.execute(
            "SELECT COUNT(*) FROM complaints WHERE status = 'Assigned'"
        ).fetchone()[0]

        in_progress = connection.execute(
            "SELECT COUNT(*) FROM complaints WHERE status = 'In Progress'"
        ).fetchone()[0]

        resolved = connection.execute(
            "SELECT COUNT(*) FROM complaints WHERE status = 'Resolved'"
        ).fetchone()[0]

    return render_template(
        "officer_dashboard.html",
        complaints=complaints,
        workers=workers,
        total=total,
        reported=reported,
        assigned=assigned,
        in_progress=in_progress,
        resolved=resolved
    )


# --------------------------------------------------
# OFFICER UPDATES NORMAL COMPLAINT STATUS
# --------------------------------------------------

@app.route(
    "/officer/update-status/<int:complaint_id>",
    methods=["POST"]
)
def update_complaint_status(complaint_id):

    if not officer_required():

        return redirect(url_for("officer_login"))

    allowed_statuses = [
        "Reported",
        "Assigned",
        "In Progress",
        "Reopened"
    ]

    new_status = request.form.get("status", "").strip()

    if new_status not in allowed_statuses:

        return (
            "Invalid status. Repair approval must use the verification process.",
            400
        )

    with get_connection() as connection:

        complaint = connection.execute("""
            SELECT status
            FROM complaints
            WHERE id = ?
        """, (complaint_id,)).fetchone()

        if complaint is None:

            return "Complaint not found.", 404

        if complaint["status"] in [
            "Pending Verification",
            "Resolved"
        ]:

            return (
                "This complaint cannot be changed through normal status updates.",
                400
            )

        connection.execute("""
            UPDATE complaints
            SET status = ?
            WHERE id = ?
        """, (new_status, complaint_id))

    return redirect(url_for("officer_dashboard"))


# --------------------------------------------------
# OFFICER APPROVES WORKER REPAIR
# --------------------------------------------------

@app.route(
    "/officer/verify-repair/<int:complaint_id>",
    methods=["POST"]
)
def verify_repair(complaint_id):

    if not officer_required():

        return redirect(url_for("officer_login"))

    with get_connection() as connection:

        complaint = connection.execute("""
            SELECT status, repair_photo_filename, worker_id
            FROM complaints
            WHERE id = ?
        """, (complaint_id,)).fetchone()

        if complaint is None:

            return "Complaint not found.", 404

        if complaint["status"] != "Pending Verification":

            return "This complaint is not awaiting verification.", 400

        if not complaint["worker_id"]:

            return "No maintenance worker is assigned to this complaint.", 400

        if not complaint["repair_photo_filename"]:

            return (
                "Cannot approve repair without the worker's repair photograph.",
                400
            )

        connection.execute("""
            UPDATE complaints
            SET status = 'Resolved'
            WHERE id = ?
              AND status = 'Pending Verification'
              AND repair_photo_filename IS NOT NULL
        """, (complaint_id,))

    return redirect(url_for("officer_dashboard"))


# --------------------------------------------------
# OFFICER REJECTS REPAIR WITH A REASON
# --------------------------------------------------

@app.route(
    "/officer/reject-repair/<int:complaint_id>",
    methods=["POST"]
)
def reject_repair(complaint_id):

    if not officer_required():

        return redirect(url_for("officer_login"))

    rejection_reason = request.form.get(
        "rejection_reason", ""
    ).strip()

    if len(rejection_reason) < 5:

        return (
            "Please enter a rejection reason of at least 5 characters.",
            400
        )

    if len(rejection_reason) > 500:

        return "Rejection reason must not exceed 500 characters.", 400

    with get_connection() as connection:

        complaint = connection.execute("""
            SELECT status, repair_photo_filename
            FROM complaints
            WHERE id = ?
        """, (complaint_id,)).fetchone()

        if complaint is None:

            return "Complaint not found.", 404

        if complaint["status"] != "Pending Verification":

            return "This complaint is not awaiting verification.", 400

        if not complaint["repair_photo_filename"]:

            return (
                "Cannot reject a repair that has no repair photograph.",
                400
            )

        connection.execute("""
            UPDATE complaints
            SET status = 'Reopened',
                rejection_reason = ?,
                repair_notes = NULL,
                repair_photo_filename = NULL
            WHERE id = ?
              AND status = 'Pending Verification'
        """, (rejection_reason, complaint_id))

    return redirect(url_for("officer_dashboard"))


# --------------------------------------------------
# OFFICER CREATES MAINTENANCE WORKER ACCOUNT
# --------------------------------------------------

@app.route("/officer/add-worker", methods=["POST"])
def add_worker():

    if not officer_required():

        return redirect(url_for("officer_login"))

    name = request.form.get("name", "").strip()

    phone = request.form.get("phone", "").strip()

    username = request.form.get("username", "").strip()

    password = request.form.get("password", "")

    if not all([name, phone, username, password]):

        return "Please fill in all worker details.", 400

    if not phone.isdigit() or len(phone) != 10:

        return "Enter a valid 10-digit mobile number.", 400

    if len(username) < 4:

        return "Username must contain at least 4 characters.", 400

    if len(password) < 8:

        return "Password must contain at least 8 characters.", 400

    password_hash = generate_password_hash(password)

    try:

        with get_connection() as connection:

            connection.execute("""
                INSERT INTO maintenance_workers
                (name, phone, username, password_hash)
                VALUES (?, ?, ?, ?)
            """, (
                name,
                phone,
                username,
                password_hash
            ))

    except sqlite3.IntegrityError:

        return "Phone number or username already exists.", 400

    return redirect(url_for("officer_dashboard"))


# --------------------------------------------------
# WORKER DASHBOARD
# --------------------------------------------------

@app.route("/worker/dashboard")
def worker_dashboard():

    if not worker_required():

        return redirect(url_for("worker_login"))

    with get_connection() as connection:

        complaints = connection.execute("""
            SELECT *
            FROM complaints
            WHERE worker_id = ?
            ORDER BY created_at DESC
        """, (session["worker_id"],)).fetchall()

    return render_template(
        "worker_dashboard.html",
        complaints=complaints,
        worker_name=session["worker_name"]
    )


# --------------------------------------------------
# WORKER UPDATES REPAIR
# --------------------------------------------------

@app.route(
    "/worker/update-repair/<int:complaint_id>",
    methods=["POST"]
)
def update_repair(complaint_id):

    if not worker_required():

        return redirect(url_for("worker_login"))

    status = request.form.get("status", "").strip()

    repair_notes = request.form.get(
        "repair_notes", ""
    ).strip()

    if status not in ["In Progress", "Pending Verification"]:

        return "Invalid repair status.", 400

    if not repair_notes:

        return "Please enter repair remarks.", 400

    repair_photo = request.files.get("repair_photo")

    repair_photo_filename = None

    if status == "Pending Verification":

        if not repair_photo or not repair_photo.filename:

            return (
                "Please upload an after-repair photograph before submitting for verification.",
                400
            )

    if repair_photo and repair_photo.filename:

        if not allowed_file(repair_photo.filename):

            return "Upload a JPG, JPEG, PNG or WEBP image.", 400

        safe_name = secure_filename(repair_photo.filename)

        if not safe_name:

            return "Invalid photograph filename.", 400

        extension = Path(safe_name).suffix.lower()

        repair_photo_filename = uuid.uuid4().hex + extension

    with get_connection() as connection:

        complaint = connection.execute("""
            SELECT id, status
            FROM complaints
            WHERE id = ? AND worker_id = ?
        """, (
            complaint_id,
            session["worker_id"]
        )).fetchone()

        if complaint is None:

            return "Complaint not found or not assigned to you.", 404

        if complaint["status"] in [
            "Pending Verification",
            "Resolved"
        ]:

            return (
                "This complaint is already submitted for verification or resolved.",
                400
            )

        if repair_photo_filename:

            repair_photo.save(
                UPLOAD_FOLDER / repair_photo_filename
            )

        connection.execute("""
            UPDATE complaints
            SET status = ?,
                repair_notes = ?,
                repair_photo_filename =
                    COALESCE(?, repair_photo_filename),
                rejection_reason =
                    CASE
                        WHEN ? = 'Pending Verification' THEN NULL
                        ELSE rejection_reason
                    END
            WHERE id = ? AND worker_id = ?
        """, (
            status,
            repair_notes,
            repair_photo_filename,
            status,
            complaint_id,
            session["worker_id"]
        ))

    return redirect(url_for("worker_dashboard"))


# --------------------------------------------------
# OFFICER ASSIGNS COMPLAINT TO WORKER
# --------------------------------------------------

@app.route(
    "/officer/assign-worker/<int:complaint_id>",
    methods=["POST"]
)
def assign_worker(complaint_id):

    if not officer_required():

        return redirect(url_for("officer_login"))

    worker_id = request.form.get("worker_id", "").strip()

    if not worker_id.isdigit():

        return "Please select a valid maintenance worker.", 400

    with get_connection() as connection:

        worker = connection.execute("""
            SELECT id
            FROM maintenance_workers
            WHERE id = ?
        """, (int(worker_id),)).fetchone()

        if worker is None:

            return "Maintenance worker not found.", 404

        complaint = connection.execute("""
            SELECT status
            FROM complaints
            WHERE id = ?
        """, (complaint_id,)).fetchone()

        if complaint is None:

            return "Complaint not found.", 404

        if complaint["status"] in [
            "Pending Verification",
            "Resolved"
        ]:

            return (
                "Cannot reassign a complaint awaiting verification or already resolved.",
                400
            )

        connection.execute("""
            UPDATE complaints
            SET worker_id = ?,
                status = 'Assigned'
            WHERE id = ?
        """, (int(worker_id), complaint_id))

    return redirect(url_for("officer_dashboard"))


# --------------------------------------------------
# LOGOUT
# --------------------------------------------------

@app.route("/worker/logout")
def worker_logout():

    session.clear()

    return redirect(url_for("worker_login"))


@app.route("/officer/logout")
def officer_logout():

    session.clear()

    return redirect(url_for("officer_login"))


# --------------------------------------------------
# FILE SIZE ERROR
# --------------------------------------------------

@app.errorhandler(413)
def file_too_large(error):

    return (
        "Photograph is too large. Maximum allowed size is 5 MB.",
        413
    )


# --------------------------------------------------
# INITIALIZE DATABASE
# --------------------------------------------------

# This runs when Flask imports the application.
# It works with both local Python and Gunicorn.

init_db()


# --------------------------------------------------
# RUN APPLICATION LOCALLY
# --------------------------------------------------

if __name__ == "__main__":

    app.run(debug=False)
