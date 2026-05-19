"""
College Leaving Certificate System — Flask Application (v2 Smart Edition)
New features: QR code on PDF, Student portal, LC request workflow, Email notifications
"""
import os
from datetime import datetime, date
from functools import wraps
from io import BytesIO
import uuid
from werkzeug.utils import secure_filename

from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, send_file, abort, jsonify
)
import string
import random
from werkzeug.security import generate_password_hash, check_password_hash
from flask_mail import Mail, Message

import config
import db as database
from pdf_generator import generate_certificate_pdf

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "fallback_secret_key")

# TEMPORARY DEBUG FLAG FOR RAILWAY
app.config["DEBUG"] = True

# Admin Creds (fallback to environ if desired)
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")

app.config['UPLOAD_FOLDER'] = os.path.join(app.root_path, 'static', 'uploads')
app.config['MAX_CONTENT_LENGTH'] = 2 * 1024 * 1024  # 2 MB limit
ALLOWED_EXTENSIONS = {'pdf', 'png', 'jpg', 'jpeg'}

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

# ── Clearance helpers ─────────────────────────────────────────────────────────
def get_clearance_status(student):
    status = {
        "Accounts": bool(student.get("fees_paid")),
        "Mess": bool(student.get("mess_paid")),
        "Library": bool(student.get("library_clear")),
        "Faculty": bool(student.get("faculty_approved")),
    }
    if bool(student.get("is_hosteller")):
        status["Hostel"] = bool(student.get("hostel_clear"))
    return status


def is_eligible(student):
    return (
        bool(student.get("fees_paid")) and
        bool(student.get("mess_paid")) and
        bool(student.get("library_clear")) and
        bool(student.get("faculty_approved")) and
        (not bool(student.get("is_hosteller")) or bool(student.get("hostel_clear")))
    )


def get_pending_clearance_reasons(student):
    missing = []
    if not bool(student.get("fees_paid")):
        missing.append("Accounts")
    if not bool(student.get("mess_paid")):
        missing.append("Mess")
    if not bool(student.get("library_clear")):
        missing.append("Library")
    if not bool(student.get("faculty_approved")):
        missing.append("Faculty")
    if bool(student.get("is_hosteller")) and not bool(student.get("hostel_clear")):
        missing.append("Hostel")
    return missing


def sync_lc_request_acceptance(student_id):
    student = database.query(
        "SELECT * FROM students WHERE student_id = %s AND is_deleted = %s",
        (student_id, False), fetchone=True,
    )
    if not student or not is_eligible(student):
        return 0

    pending_requests = database.query(
        "SELECT * FROM lc_requests WHERE student_id = %s AND status = %s",
        (student_id, "pending"), fetchall=True,
    )
    accepted_count = 0
    for req in pending_requests or []:
        database.query(
            "UPDATE lc_requests SET status = %s, admin_note = %s WHERE request_id = %s",
            ("accepted", None, req["request_id"]),
            commit=True,
        )
        accepted_count += 1
    return accepted_count


def get_clearance_progress(student):
    status = get_clearance_status(student)
    total = len(status)
    completed = sum(1 for ok in status.values() if ok)
    return completed, total


def record_audit(user_type, user_id, action, student_id=None, request_id=None, note=None):
    database.query(
        "INSERT INTO audit_logs (user_type, user_id, action, student_id, request_id, note)"
        " VALUES (%s,%s,%s,%s,%s,%s)",
        (user_type, user_id, action, student_id, request_id, note),
        commit=True,
    )

# ── Mail setup ────────────────────────────────────────────────────────────────
app.config.update(
    MAIL_SERVER         = config.MAIL_SERVER,
    MAIL_PORT           = config.MAIL_PORT,
    MAIL_USE_TLS        = config.MAIL_USE_TLS,
    MAIL_USERNAME       = config.MAIL_USERNAME,
    MAIL_PASSWORD       = config.MAIL_PASSWORD,
    MAIL_DEFAULT_SENDER = config.MAIL_DEFAULT_SENDER,
)
mail = Mail(app)


# ── Helpers ────────────────────────────────────────────────────────────────────
def send_email(to, subject, body_html):
    """Send email only when MAIL_ENABLED=true in .env."""
    if not config.MAIL_ENABLED or not to:
        return
    try:
        msg = Message(subject, recipients=[to], html=body_html)
        mail.send(msg)
    except Exception as e:
        app.logger.warning(f"Email send failed: {e}")


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "admin_id" not in session:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def staff_login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "staff_id" not in session:
            flash("Please log in to your staff account.", "warning")
            return redirect(url_for("staff_login"))
        return f(*args, **kwargs)
    return decorated


def student_login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "student_user_id" not in session and "student_registration_id" not in session:
            flash("Please log in to your student account.", "warning")
            return redirect(url_for("student_login"))
        return f(*args, **kwargs)
    return decorated


def role_required(required_role):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if session.get("role") != required_role:
                flash("Unauthorized access.", "danger")
                return redirect(url_for("login"))
            return f(*args, **kwargs)
        return decorated
    return decorator


STAFF_ROLES = ("accounts", "mess", "library", "faculty", "hostel")


def get_dashboard_redirect(role):
    if role == "admin":
        return url_for("dashboard")
    if role == "student":
        return url_for("student_dashboard")
    if role in STAFF_ROLES:
        return url_for("role_dashboard", role=role)
    return url_for("login")


# ── STAFF AUTH
@app.route("/staff/login", methods=["GET", "POST"])
def staff_login():
    if "staff_id" in session:
        return redirect(url_for("staff_dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        user = database.query(
            "SELECT * FROM users WHERE username = %s AND role IN ('accounts','mess','library','faculty','hostel')",
            (username,), fetchone=True,
        )
        if user and check_password_hash(user["password_hash"], password):
            session["staff_id"] = user["id"]
            session["staff_username"] = user["username"]
            session["staff_role"] = user["role"]
            session["role"] = user["role"]
            flash(f"Welcome, {user['username']}!", "success")
            return redirect(get_dashboard_redirect(user["role"]))
        flash("Invalid staff username or password.", "danger")
    return render_template("staff/login.html")


@app.route("/staff/logout")
def staff_logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/staff/dashboard")
@staff_login_required
def staff_dashboard():
    staff = database.query("SELECT * FROM users WHERE id = %s", (session["staff_id"],), fetchone=True)
    if not staff:
        session.clear()
        return redirect(url_for("staff_login"))

    role = staff["role"]
    field_map = {
        "accounts": ("fees_paid", "Fees Cleared"),
        "mess": ("mess_paid", "Mess Dues Cleared"),
        "library": ("library_clear", "Library Clearance"),
        "faculty": ("faculty_approved", "Faculty Clearance"),
        "hostel": ("hostel_clear", "Hostel Clearance"),
    }
    field_name, label = field_map.get(role, ("fees_paid", "Clearance"))
    query = "SELECT * FROM students WHERE is_deleted = %s"
    params = [False]
    if role == "hostel":
        query += " AND is_hosteller = %s AND hostel_clear = %s"
        params.extend((True, False))
    else:
        query += f" AND {field_name} = %s"
        params.append(False)
    query += " ORDER BY student_id DESC"
    students = database.query(query, tuple(params), fetchall=True)
    # Compute quick metrics for the staff dashboard
    total_shown = len(students or [])
    pending_count = sum(1 for s in (students or []) if not database._normalize_boolean(s.get(field_name)))
    cleared_count = total_shown - pending_count

    return render_template("staff/dashboard.html", staff=staff, students=students or [],
                           field_name=field_name, label=label, role=role,
                           total_shown=total_shown, pending_count=pending_count, cleared_count=cleared_count,
                           )


@app.route("/accounts")
@staff_login_required
def accounts_dashboard():
    if session.get("role") != "accounts":
        abort(403)
    return staff_dashboard()


@app.route("/mess")
@staff_login_required
def mess_dashboard():
    if session.get("role") != "mess":
        abort(403)
    return staff_dashboard()


@app.route("/library")
@staff_login_required
def library_dashboard():
    if session.get("role") != "library":
        abort(403)
    return staff_dashboard()


@app.route("/faculty")
@staff_login_required
def faculty_dashboard():
    if session.get("role") != "faculty":
        abort(403)
    return staff_dashboard()


@app.route("/hostel")
@staff_login_required
def hostel_dashboard():
    if session.get("role") != "hostel":
        abort(403)
    return staff_dashboard()


@app.route("/<role>")
@staff_login_required
def role_dashboard(role):
    if role not in STAFF_ROLES or session.get("role") != role:
        abort(403)
    return staff_dashboard()


@app.route("/<role>/approve/<int:student_id>", methods=["POST"])
@staff_login_required
def role_approve(role, student_id):
    if role not in STAFF_ROLES or session.get("role") != role:
        abort(403)
    return staff_update_clearance(student_id)


@app.route("/staff/student/<int:student_id>/update-clearance", methods=["POST"])
@staff_login_required
def staff_update_clearance(student_id):
    staff = database.query("SELECT * FROM users WHERE id = %s", (session["staff_id"],), fetchone=True)
    if not staff:
        abort(403)

    role = staff["role"]
    field_map = {
        "accounts": ("fees_paid", "Accounts clearance marked", "Accounts"),
        "mess": ("mess_paid", "Mess dues cleared", "Mess"),
        "library": ("library_clear", "Library clearance marked", "Library"),
        "faculty": ("faculty_approved", "Faculty clearance marked", "Faculty"),
        "hostel": ("hostel_clear", "Hostel clearance marked", "Hostel"),
    }
    if role not in field_map:
        abort(403)

    field_name, success_text, label = field_map[role]
    database.query(
        f"UPDATE students SET {field_name} = %s WHERE student_id = %s",
        (True, student_id), commit=True,
    )

    student = database.query("SELECT * FROM students WHERE student_id = %s", (student_id,), fetchone=True)
    if student:
        accepted_requests = sync_lc_request_acceptance(student_id)
        record_audit(
            user_type="staff",
            user_id=staff["id"],
            action=f"Updated {field_name} for student",
            student_id=student_id,
            note=f"{role} clearance confirmed",
        )
        if student.get("email"):
            send_email(
                to=student["email"],
                subject="Clearance Updated",
                body_html=f"<p>Dear <strong>{student['name']}</strong>,</p>"
                          f"<p>Your {label.lower()} has been updated by the {role.capitalize()} team.</p>"
                          f"<p>Current clearance status is now: <strong>checked</strong>.</p>"
                          f"<p>Thank you.</p>",
            )
        if accepted_requests:
            flash(f"{accepted_requests} pending LC request(s) are now accepted and ready for admin approval.", "info")

    flash(success_text + ".", "success")
    return redirect(url_for("staff_dashboard"))


# ── DB + Admin seed ────────────────────────────────────────────────────────────
def init_app():
    database.init_db()
    existing = database.query(
        "SELECT id FROM users WHERE username = %s AND role = %s",
        (config.ADMIN_USERNAME, "admin"), fetchone=True,
    )
    if not existing:
        database.query(
            "INSERT INTO users (username, password_hash, role, department_name) VALUES (%s, %s, %s, %s)",
            (config.ADMIN_USERNAME, generate_password_hash(config.ADMIN_PASSWORD), "admin", "Administration"),
            commit=True,
        )

    sample_users = [
        ("accounts1", "accounts", "accounts@college.edu", "accounts123"),
        ("mess1", "mess", "mess@college.edu", "mess123"),
        ("library1", "library", "library@college.edu", "library123"),
        ("faculty1", "faculty", "faculty@college.edu", "faculty123"),
        ("hostel1", "hostel", "hostel@college.edu", "hostel123"),
    ]
    for username, role, email, password in sample_users:
        existing_user = database.query(
            "SELECT * FROM users WHERE username = %s",
            (username,),
            fetchone=True,
        )

        if not existing_user:
            database.query(
                "INSERT INTO users (username, password_hash, email, role, department_name) VALUES (%s, %s, %s, %s, %s)",
                (username, generate_password_hash(password), email, role, role.capitalize()),
                commit=True,
            )


# Initialize the database immediately so it works with Gunicorn
init_app()

# ═══════════════════════════════════════════════════════════════════════════════
#  ADMIN AUTH
# ═══════════════════════════════════════════════════════════════════════════════
@app.route("/")
def index():
    if "student_user_id" in session:
        return redirect(url_for("student_dashboard"))
    if session.get("role") in ("accounts", "mess", "library", "faculty", "hostel"):
        return redirect(get_dashboard_redirect(session.get("role")))
    if session.get("role") == "admin":
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))

@app.route("/test")
def test():
    return "App Working ✅"


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("role") in ("accounts", "mess", "library", "faculty", "hostel"):
        return redirect(get_dashboard_redirect(session.get("role")))
    if session.get("role") == "admin":
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        role = request.form.get("role", "").strip()
        user = database.query(
            "SELECT * FROM users WHERE username = %s AND role = %s",
            (username, role), fetchone=True,
        )
        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["role"]    = user["role"]
            session["username"] = user["username"]
            if user["role"] == "admin":
                session["admin_id"] = user["id"]
                session["admin_username"] = user["username"]
            else:
                session["staff_id"] = user["id"]
                session["staff_username"] = user["username"]
                session["staff_role"] = user["role"]
            flash(f"Welcome back, {user['username']}!", "success")
            return redirect(get_dashboard_redirect(user["role"]))
        flash("Invalid username, password, or role.", "danger")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))

@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        role = request.form.get("role", "student")
        username = request.form.get("username", "").strip()
        
        new_pwd = ''.join(random.choices(string.ascii_letters + string.digits, k=8))
        hashed = generate_password_hash(new_pwd)
        
        if role == "student":
            user = database.query("SELECT id, email FROM student_users WHERE username = %s", (username,), fetchone=True)
            if user:
                database.query("UPDATE student_users SET password_hash = %s WHERE id = %s", (hashed, user["id"]), commit=True)
                if user.get("email"):
                    send_email(
                        to=user["email"],
                        subject="DLCS - Password Reset",
                        body_html=f"<p>Hello,</p><p>Your student portal password has been reset. Your new temporary password is: <strong>{new_pwd}</strong></p><p>Please log in.</p>"
                    )
                    flash("Password reset! Check your email for the new password.", "success")
                else:
                    flash(f"Password reset! Your temporary password is: {new_pwd} (No email on file)", "success")
                return redirect(url_for('student_login'))
            else:
                flash("Student username not found.", "danger")
        else:
            user = database.query("SELECT id, email FROM users WHERE username = %s AND role = %s", (username, role), fetchone=True)
            if user:
                database.query("UPDATE users SET password_hash = %s WHERE id = %s", (hashed, user["id"]), commit=True)
                if user.get("email"):
                    send_email(
                        to=user["email"],
                        subject="DLCS - Password Reset",
                        body_html=f"<p>Hello,</p><p>Your password has been reset. Your new temporary password is: <strong>{new_pwd}</strong></p><p>Please log in.</p>"
                    )
                    flash("Password reset! Check your email for the new password.", "success")
                else:
                    flash(f"Password reset! Your temporary password is: {new_pwd} (No email on file)", "success")
                return redirect(url_for('login'))
            else:
                flash(f"{role.capitalize()} username not found.", "danger")
    return render_template("forgot_password.html")


# ═══════════════════════════════════════════════════════════════════════════════
#  ADMIN DASHBOARD
# ═══════════════════════════════════════════════════════════════════════════════
@app.route("/dashboard")
@login_required
def dashboard():
    total_students = database.query(
        "SELECT COUNT(*) AS cnt FROM students WHERE is_deleted = %s", (False,), fetchone=True
    )
    total_certs = database.query(
        "SELECT COUNT(*) AS cnt FROM certificates", (), fetchone=True
    )
    total_requests = database.query(
        "SELECT COUNT(*) AS cnt FROM lc_requests", (), fetchone=True
    )
    approved_requests = database.query(
        "SELECT COUNT(*) AS cnt FROM lc_requests WHERE status = %s", ("approved",), fetchone=True
    )
    rejected_requests = database.query(
        "SELECT COUNT(*) AS cnt FROM lc_requests WHERE status = %s", ("rejected",), fetchone=True
    )
    pending_requests = database.query(
        "SELECT COUNT(*) AS cnt FROM lc_requests WHERE status = %s", ("pending",), fetchone=True
    )
    pending_dues = database.query(
        "SELECT COUNT(*) AS cnt FROM students WHERE is_deleted = %s AND (fees_paid = %s OR mess_paid = %s OR library_clear = %s OR faculty_approved = %s OR (is_hosteller = %s AND hostel_clear = %s))",
        (False, False, False, False, False, True, False), fetchone=True,
    )
    dep_pending = {
        "Accounts": database.query("SELECT COUNT(*) AS cnt FROM students WHERE is_deleted=%s AND fees_paid=%s", (False, False), fetchone=True)["cnt"],
        "Mess": database.query("SELECT COUNT(*) AS cnt FROM students WHERE is_deleted=%s AND mess_paid=%s", (False, False), fetchone=True)["cnt"],
        "Library": database.query("SELECT COUNT(*) AS cnt FROM students WHERE is_deleted=%s AND library_clear=%s", (False, False), fetchone=True)["cnt"],
        "Faculty": database.query("SELECT COUNT(*) AS cnt FROM students WHERE is_deleted=%s AND faculty_approved=%s", (False, False), fetchone=True)["cnt"],
        "Hostel": database.query("SELECT COUNT(*) AS cnt FROM students WHERE is_deleted=%s AND is_hosteller=%s AND hostel_clear=%s", (False, True, False), fetchone=True)["cnt"],
    }
    recent_certs = database.query(
        """SELECT c.certificate_number, c.issue_date, s.name, s.course, s.department
           FROM certificates c JOIN students s ON c.student_id = s.student_id
           ORDER BY c.created_at DESC LIMIT 5""",
        fetchall=True,
    )
    return render_template(
        "dashboard.html",
        total_students   = total_students["cnt"]    if total_students    else 0,
        total_certs      = total_certs["cnt"]       if total_certs       else 0,
        total_requests   = total_requests["cnt"]    if total_requests   else 0,
        approved_requests= approved_requests["cnt"] if approved_requests else 0,
        rejected_requests= rejected_requests["cnt"] if rejected_requests else 0,
        pending_requests = pending_requests["cnt"]  if pending_requests  else 0,
        pending_dues     = pending_dues["cnt"]      if pending_dues     else 0,
        dep_pending      = dep_pending,
        recent_certs     = recent_certs or [],
    )


# ═══════════════════════════════════════════════════════════════════════════════
#  STUDENTS (ADMIN)
# ═══════════════════════════════════════════════════════════════════════════════
@app.route("/students")
@login_required
def students_list():
    search   = request.args.get("q", "").strip()
    page     = int(request.args.get("page", 1))
    per_page = 15
    offset   = (page - 1) * per_page
    like     = f"%{search.lower()}%"

    if search:
        students = database.query(
            """SELECT * FROM students WHERE is_deleted = %s AND
               (LOWER(name) LIKE %s OR LOWER(course) LIKE %s OR LOWER(department) LIKE %s)
               ORDER BY student_id DESC LIMIT %s OFFSET %s""",
            (False, like, like, like, per_page, offset), fetchall=True,
        )
        total = database.query(
            """SELECT COUNT(*) AS cnt FROM students WHERE is_deleted = %s AND
               (LOWER(name) LIKE %s OR LOWER(course) LIKE %s OR LOWER(department) LIKE %s)""",
            (False, like, like, like), fetchone=True,
        )
    else:
        students = database.query(
            "SELECT * FROM students WHERE is_deleted = %s ORDER BY student_id DESC LIMIT %s OFFSET %s",
            (False, per_page, offset), fetchall=True,
        )
        total = database.query(
            "SELECT COUNT(*) AS cnt FROM students WHERE is_deleted = %s", (False,), fetchone=True,
        )

    total_count = total["cnt"] if total else 0
    total_pages = max(1, (total_count + per_page - 1) // per_page)
    return render_template("students/list.html", students=students or [], search=search,
                           page=page, total_pages=total_pages, total_count=total_count)


@app.route("/students/add", methods=["GET", "POST"])
@login_required
def students_add():
    if request.method == "POST":
        f = request.form
        
        dob_date = f.get("dob_date", "")
        dob_month = f.get("dob_month", "")
        dob_year = f.get("dob_year", "")
        dob = f"{dob_year}-{dob_month}-{dob_date}" if dob_year and dob_month and dob_date else f.get("dob", "")
        
        dept = f.get("department", "").strip()
        if dept == "Other":
            dept = f.get("other_department", "Other").strip()
            
        gap_applicable = True if f.get("gap_year_applicable") else False
        gap_years = int(f.get("gap_years", 0)) if gap_applicable and f.get("gap_years") else 0
        
        gap_cert_path = None
        if gap_applicable and 'gap_certificate' in request.files:
            file = request.files['gap_certificate']
            if file and file.filename != '' and allowed_file(file.filename):
                filename = secure_filename(file.filename)
                unique_filename = f"{uuid.uuid4().hex}_{filename}"
                file.save(os.path.join(app.config['UPLOAD_FOLDER'], unique_filename))
                gap_cert_path = f"uploads/{unique_filename}"
                
        try:
            database.query(
                """INSERT INTO students
                   (name,father_name,mother_name,dob,gender,address,
                    course,department,admission_year,admission_type,passing_year,leaving_year,
                    leaving_date,reason_for_leaving,conduct,academic_status,
                    gap_year_applicable,gap_years,gap_certificate_path,email,phone)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    f["name"].strip(), f["father_name"].strip(),
                    f.get("mother_name","").strip() or None,
                    dob, f.get("gender",""),
                    f.get("address","").strip() or None,
                    f["course"].strip(), dept,
                    int(f["admission_year"]), f.get("admission_type", "First Year"),
                    int(f["passing_year"]) if f.get("passing_year") else None,
                    int(f["leaving_year"]),
                    f.get("leaving_date") or None,
                    f.get("reason_for_leaving","").strip() or None,
                    f.get("conduct","Good"),
                    f.get("academic_status","Regular"),
                    gap_applicable, gap_years, gap_cert_path,
                    f.get("email","").strip() or None,
                    f.get("phone","").strip() or None,
                ),
                commit=True,
            )
            
            # Get the student_id of the newly added student
            student = database.query(
                "SELECT student_id FROM students WHERE name=%s ORDER BY student_id DESC LIMIT 1",
                (f["name"].strip(),), fetchone=True
            )
            
            if student:
                # Create a pending LC request for this student
                database.query(
                    "INSERT INTO lc_requests (student_id, status, reason) VALUES (%s, %s, %s)",
                    (student["student_id"], "pending", "Added by admin"),
                    commit=True
                )
            
            flash("Student added successfully!", "success")
            return redirect(url_for("students_list"))
        except Exception as e:
            flash(f"Error adding student: {e}", "danger")
    return render_template("students/add.html")


@app.route("/students/<int:student_id>")
@login_required
def students_view(student_id):
    student = database.query(
        "SELECT * FROM students WHERE student_id = %s AND is_deleted = %s",
        (student_id, False), fetchone=True,
    )
    if not student:
        abort(404)
    certs = database.query(
        "SELECT * FROM certificates WHERE student_id = %s ORDER BY created_at DESC",
        (student_id,), fetchall=True,
    )
    has_portal = database.query(
        "SELECT id FROM student_users WHERE student_id = %s", (student_id,), fetchone=True
    )
    return render_template("students/view.html", student=student,
                           certs=certs or [], has_portal=bool(has_portal))


@app.route("/students/<int:student_id>/edit", methods=["GET", "POST"])
@login_required
def students_edit(student_id):
    student = database.query(
        "SELECT * FROM students WHERE student_id = %s AND is_deleted = %s",
        (student_id, False), fetchone=True,
    )
    if not student:
        abort(404)
    if request.method == "POST":
        f = request.form
        
        dob_date = f.get("dob_date", "")
        dob_month = f.get("dob_month", "")
        dob_year = f.get("dob_year", "")
        dob = f"{dob_year}-{dob_month}-{dob_date}" if dob_year and dob_month and dob_date else f.get("dob", "")
        
        dept = f.get("department", "").strip()
        if dept == "Other":
            dept = f.get("other_department", "Other").strip()
            
        gap_applicable = True if f.get("gap_year_applicable") else False
        gap_years = int(f.get("gap_years", 0)) if gap_applicable and f.get("gap_years") else 0
        
        gap_cert_path = student.get("gap_certificate_path")
        if gap_applicable and 'gap_certificate' in request.files:
            file = request.files['gap_certificate']
            if file and file.filename != '' and allowed_file(file.filename):
                filename = secure_filename(file.filename)
                unique_filename = f"{uuid.uuid4().hex}_{filename}"
                file.save(os.path.join(app.config['UPLOAD_FOLDER'], unique_filename))
                gap_cert_path = f"uploads/{unique_filename}"
                
        try:
            database.query(
                """UPDATE students SET name=%s,father_name=%s,mother_name=%s,dob=%s,gender=%s,
                   address=%s,course=%s,department=%s,admission_year=%s,admission_type=%s,passing_year=%s,
                   leaving_year=%s,leaving_date=%s,reason_for_leaving=%s,conduct=%s,academic_status=%s,
                   gap_year_applicable=%s,gap_years=%s,gap_certificate_path=%s,email=%s,phone=%s WHERE student_id=%s""",
                (
                    f["name"].strip(), f["father_name"].strip(),
                    f.get("mother_name","").strip() or None,
                    dob, f.get("gender",""),
                    f.get("address","").strip() or None,
                    f["course"].strip(), dept,
                    int(f["admission_year"]), f.get("admission_type", "First Year"),
                    int(f["passing_year"]) if f.get("passing_year") else None,
                    int(f["leaving_year"]),
                    f.get("leaving_date") or None,
                    f.get("reason_for_leaving","").strip() or None,
                    f.get("conduct","Good"),
                    f.get("academic_status","Regular"),
                    gap_applicable, gap_years, gap_cert_path,
                    f.get("email","").strip() or None,
                    f.get("phone","").strip() or None,
                    student_id,
                ),
                commit=True,
            )
            flash("Student updated successfully!", "success")
            return redirect(url_for("students_view", student_id=student_id))
        except Exception as e:
            flash(f"Error updating: {e}", "danger")
    return render_template("students/edit.html", student=student)


@app.route("/staff/users")
@login_required
def staff_users_list():
    users = database.query("SELECT * FROM users WHERE role IN ('accounts','mess','library','faculty','hostel') ORDER BY created_at DESC", fetchall=True)
    return render_template("staff/list.html", users=users or [])


@app.route("/staff/users/add", methods=["GET", "POST"])
@login_required
def staff_users_add():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        role = request.form.get("role", "accounts")
        email = request.form.get("email", "").strip() or None
        department_name = request.form.get("department_name", "").strip() or None

        if not username or not password or not role:
            flash("Username, password, and role are required.", "danger")
            return render_template("staff/add.html")

        hashed = generate_password_hash(password)
        try:
            database.query(
                "INSERT INTO users (username, password_hash, email, role, department_name) VALUES (%s,%s,%s,%s,%s)",
                (username, hashed, email, role, department_name), commit=True,
            )
            flash("Staff user created successfully!", "success")
            return redirect(url_for("staff_users_list"))
        except Exception as e:
            flash(f"Unable to create staff user: {e}", "danger")
    return render_template("staff/add.html")


@app.route("/staff/users/<int:user_id>/delete", methods=["POST"])
@login_required
def staff_users_delete(user_id):
    database.query("DELETE FROM users WHERE id = %s", (user_id,), commit=True)
    flash("Staff user removed.", "info")
    return redirect(url_for("staff_users_list"))


@app.route("/students/<int:student_id>/delete", methods=["POST"])
@login_required
def students_delete(student_id):
    database.query(
        "UPDATE students SET is_deleted = %s WHERE student_id = %s",
        (True, student_id), commit=True,
    )
    flash("Student record removed.", "info")
    return redirect(url_for("students_list"))


@app.route("/students/<int:student_id>/create-portal", methods=["POST"])
@login_required
def create_student_portal(student_id):
    """Create a student portal account so they can log in and request LCs."""
    student = database.query(
        "SELECT * FROM students WHERE student_id = %s AND is_deleted = %s",
        (student_id, False), fetchone=True,
    )
    if not student:
        abort(404)
    existing = database.query(
        "SELECT id FROM student_users WHERE student_id = %s", (student_id,), fetchone=True
    )
    if existing:
        flash("Portal account already exists for this student.", "warning")
        return redirect(url_for("students_view", student_id=student_id))

    username = f"stu{student_id:04d}"
    # Default password = student's DOB without dashes (e.g. 20020615)
    raw_dob = str(student.get("dob", "")).replace("-", "")
    password = raw_dob if raw_dob else "student123"
    hashed   = generate_password_hash(password)

    database.query(
        "INSERT INTO student_users (student_id, username, password_hash, email) VALUES (%s,%s,%s,%s)",
        (student_id, username, hashed, student.get("email")),
        commit=True,
    )
    flash(
        f"Portal account created! Username: {username}  |  Password: {password}",
        "success"
    )
    return redirect(url_for("students_view", student_id=student_id))


# ═══════════════════════════════════════════════════════════════════════════════
#  CERTIFICATES (ADMIN)
# ═══════════════════════════════════════════════════════════════════════════════
def _do_generate(student_id, generated_by, request_id=None):
    """Core certificate generation logic — shared by admin and request approval."""
    student = database.query(
        "SELECT * FROM students WHERE student_id = %s AND is_deleted = %s",
        (student_id, False), fetchone=True,
    )
    if not student:
        return None, None

    today = date.today().isoformat()
    cert_number = database.next_cert_number(None, None)
    cert = database.query(
        """INSERT INTO certificates (student_id, certificate_number, issue_date, generated_by)
           VALUES (%s,%s,%s,%s)""",
        (student_id, cert_number, today, generated_by),
        fetchone=True,
        commit=True,
    )
    cert_id = cert["certificate_id"] if cert else None

    # If tied to a request, mark it approved.
    if request_id:
        database.query(
            "UPDATE lc_requests SET status='approved', certificate_id=%s WHERE request_id=%s",
            (cert_id, request_id),
            commit=True,
        )

    # Email notification
    student_email = student.get("email")
    send_email(
        to       = student_email,
        subject  = f"Your Leaving Certificate is Ready — {cert_number}",
        body_html= f"""
        <h2>Leaving Certificate Generated</h2>
        <p>Dear <strong>{student['name']}</strong>,</p>
        <p>Your Leaving Certificate has been generated successfully.</p>
        <p><strong>Certificate Number:</strong> {cert_number}</p>
        <p>You can verify your certificate at:<br>
           <a href="{config.APP_BASE_URL}/verify/{cert_number}">
           {config.APP_BASE_URL}/verify/{cert_number}</a></p>
        <p>Regards,<br>{config.COLLEGE_NAME}</p>
        """,
    )
    return cert_id, cert_number


@app.route("/certificates/generate/<int:student_id>", methods=["POST"])
@login_required
def certificates_generate(student_id):
    cert_id, cert_number = _do_generate(
        student_id, session.get("admin_username", "admin")
    )
    if not cert_id:
        abort(404)
    flash(f"Certificate {cert_number} generated successfully!", "success")
    return redirect(url_for("certificates_download", cert_id=cert_id))


@app.route("/certificates/download/<int:cert_id>")
@login_required
def certificates_download(cert_id):
    cert    = database.query("SELECT * FROM certificates WHERE certificate_id = %s", (cert_id,), fetchone=True)
    if not cert:
        abort(404)
    student = database.query("SELECT * FROM students WHERE student_id = %s", (cert["student_id"],), fetchone=True)
    if not student:
        abort(404)
    pdf_bytes = generate_certificate_pdf(student, cert)
    filename  = f"LC_{student['name'].replace(' ','_')}_{cert['certificate_number']}.pdf"
    return send_file(BytesIO(pdf_bytes), mimetype="application/pdf",
                     as_attachment=False, download_name=filename)


@app.route("/certificates/download/<int:cert_id>/save")
@login_required
def certificates_save(cert_id):
    cert    = database.query("SELECT * FROM certificates WHERE certificate_id = %s", (cert_id,), fetchone=True)
    if not cert:
        abort(404)
    student = database.query("SELECT * FROM students WHERE student_id = %s", (cert["student_id"],), fetchone=True)
    if not student:
        abort(404)
    pdf_bytes = generate_certificate_pdf(student, cert)
    filename  = f"LC_{student['name'].replace(' ','_')}_{cert['certificate_number']}.pdf"
    return send_file(BytesIO(pdf_bytes), mimetype="application/pdf",
                     as_attachment=True, download_name=filename)


@app.route("/certificates")
@login_required
def certificates_list():
    certs = database.query(
        """SELECT c.*, s.name AS student_name, s.course, s.department
           FROM certificates c JOIN students s ON c.student_id = s.student_id
           ORDER BY c.created_at DESC""",
        fetchall=True,
    )
    return render_template("certificates/list.html", certs=certs or [])


# ── Public QR Verification ────────────────────────────────────────────────────
@app.route("/verify/<cert_number>")
def verify_certificate(cert_number):
    cert = database.query(
        "SELECT * FROM certificates WHERE certificate_number = %s", (cert_number,), fetchone=True
    )
    if not cert:
        return render_template("verify.html", valid=False, cert_number=cert_number)
    student = database.query(
        "SELECT * FROM students WHERE student_id = %s", (cert["student_id"],), fetchone=True
    )
    return render_template("verify.html", valid=True, cert=cert, student=student)


# ═══════════════════════════════════════════════════════════════════════════════
#  LC REQUESTS (ADMIN view)
# ═══════════════════════════════════════════════════════════════════════════════
@app.route("/requests")
@login_required
def requests_list():
    reqs = database.query(
        """SELECT r.*, s.name AS student_name, s.course, s.department
           FROM lc_requests r JOIN students s ON r.student_id = s.student_id
           ORDER BY r.created_at DESC""",
        fetchall=True,
    )
    if reqs:
        for req in reqs:
            student = database.query(
                "SELECT * FROM students WHERE student_id = %s", (req["student_id"],), fetchone=True
            )
            req["missing_issues"] = get_pending_clearance_reasons(student) if student else []
            if req["status"] == "pending" and student and not req["missing_issues"]:
                database.query(
                    "UPDATE lc_requests SET status = %s, admin_note = %s WHERE request_id = %s",
                    ("accepted", None, req["request_id"]),
                    commit=True,
                )
                req["status"] = "accepted"
                req["missing_issues"] = []
            req["clearance_complete"] = req["status"] in ("accepted", "approved") and not req["missing_issues"]
            req["can_admin_generate"] = req["status"] == "accepted" and req["clearance_complete"]
    return render_template("requests/list.html", reqs=reqs or [])


@app.route("/requests/<int:request_id>/approve", methods=["POST"])
@login_required
def requests_approve(request_id):
    req = database.query(
        "SELECT * FROM lc_requests WHERE request_id = %s", (request_id,), fetchone=True
    )
    if not req or req["status"] not in ("pending", "accepted"):
        flash("Request not found or already processed.", "warning")
        return redirect(url_for("requests_list"))

    student = database.query(
        "SELECT * FROM students WHERE student_id = %s", (req["student_id"],), fetchone=True
    )
    if not student:
        flash("Student record not found.", "danger")
        return redirect(url_for("requests_list"))

    missing = get_pending_clearance_reasons(student)
    if missing:
        note = "Pending clearance: " + ", ".join(missing)
        flash(f"Certificate cannot be generated — {note}", "warning")
        if student.get("email"):
            send_email(
                to=student["email"],
                subject="LC Request Pending Clearance",
                body_html=f"<p>Dear <strong>{student['name']}</strong>,</p>"
                          f"<p>Your LC request is still pending because the following clearance items are incomplete:</p>"
                          f"<ul>{''.join(f'<li>{item}</li>' for item in missing)}</ul>"
                          f"<p>Please ask the respective department to update your clearance status.</p>",
            )
        record_audit(
            user_type="admin",
            user_id=session.get("admin_id"),
            action="Attempted approval blocked",
            student_id=student["student_id"],
            request_id=request_id,
            note=note,
        )
        return redirect(url_for("requests_list"))

    if req["status"] == "pending":
        database.query(
            "UPDATE lc_requests SET status = %s, admin_note = %s WHERE request_id = %s",
            ("accepted", None, request_id),
            commit=True,
        )

    cert_id, cert_number = _do_generate(
        req["student_id"], session.get("admin_username", "admin"), request_id=request_id
    )
    if cert_id:
        flash(f"Request approved — Certificate {cert_number} generated!", "success")
        record_audit(
            user_type="admin",
            user_id=session.get("admin_id"),
            action="Approved LC request",
            student_id=student["student_id"],
            request_id=request_id,
            note=f"Certificate {cert_number} created",
        )
    return redirect(url_for("requests_list"))


@app.route("/requests/<int:request_id>/reject", methods=["POST"])
@login_required
def requests_reject(request_id):
    note = request.form.get("admin_note", "").strip()
    req = database.query("SELECT * FROM lc_requests WHERE request_id = %s", (request_id,), fetchone=True)
    if not req:
        flash("Request not found.", "warning")
        return redirect(url_for("requests_list"))
    database.query(
        "UPDATE lc_requests SET status='rejected', admin_note=%s WHERE request_id=%s",
        (note or "Rejected by admin.", request_id),
        commit=True,
    )
    student = database.query("SELECT * FROM students WHERE student_id = %s", (req["student_id"],), fetchone=True)
    if student and student.get("email"):
        send_email(
            to=student["email"],
            subject="Your LC Request Has Been Rejected",
            body_html=f"<p>Dear <strong>{student['name']}</strong>,</p>"
                      f"<p>Your leaving certificate request was rejected by the admin team.</p>"
                      f"<p><strong>Reason:</strong> {note or 'No reason provided'}</p>",
        )
    record_audit(
        user_type="admin",
        user_id=session.get("admin_id"),
        action="Rejected LC request",
        student_id=student["student_id"] if student else None,
        request_id=request_id,
        note=note or "Rejected by admin.",
    )
    flash("Request rejected.", "info")
    return redirect(url_for("requests_list"))


# ═══════════════════════════════════════════════════════════════════════════════
#  STUDENT PORTAL
# ═══════════════════════════════════════════════════════════════════════════════
@app.route("/student/login", methods=["GET", "POST"])
def student_login():
    if "student_user_id" in session:
        return redirect(url_for("student_dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = database.query(
            "SELECT * FROM student_users WHERE username = %s", (username,), fetchone=True
        )
        if user and check_password_hash(user["password_hash"], password):
            session["student_user_id"] = user["id"]
            session["student_id"]      = user["student_id"]
            session["role"]            = "student"
            flash("Welcome to your LC Portal!", "success")
            return redirect(url_for("student_dashboard"))
        reg = database.query(
            "SELECT * FROM student_registrations WHERE username = %s", (username,), fetchone=True
        )
        if reg and check_password_hash(reg["password_hash"], password):
            session["student_registration_id"] = reg["reg_id"]
            session["student_username"] = reg["username"]
            session["role"] = "student"
            flash("Your registration is pending admin approval. You can log in to check the status.", "warning")
            return redirect(url_for("student_dashboard"))
        flash("Invalid username or password.", "danger")
    return render_template("student/login.html")


@app.route("/student/dashboard")
@student_login_required
def student_dashboard():
    student_id = session.get("student_id")
    student = None
    requests = []
    clearance_status = {}
    completed, total = 0, 0
    missing = []

    if student_id:
        student = database.query(
            "SELECT * FROM students WHERE student_id = %s", (student_id,), fetchone=True
        )
        requests = database.query(
            """SELECT r.*, c.certificate_number FROM lc_requests r
               LEFT JOIN certificates c ON r.certificate_id = c.certificate_id
               WHERE r.student_id = %s ORDER BY r.created_at DESC""",
            (student_id,), fetchall=True,
        )
        clearance_status = get_clearance_status(student) if student else {}
        completed, total = get_clearance_progress(student) if student else (0, 0)
        missing = get_pending_clearance_reasons(student) if student else []
    else:
        reg_id = session.get("student_registration_id")
        if reg_id:
            reg = database.query(
                "SELECT * FROM student_registrations WHERE reg_id = %s", (reg_id,), fetchone=True
            )
            if reg:
                student = reg
                clearance_status = {}
                missing = []
    return render_template(
        "student/dashboard.html",
        student=student,
        requests=requests or [],
        clearance_status=clearance_status,
        clearance_completed=completed,
        clearance_total=total,
        missing_items=missing,
        eligible=is_eligible(student) if student else False,
        portal_approved=bool(student_id),
    )


@app.route("/student/request-lc", methods=["POST"])
@student_login_required
def student_request_lc():
    if "student_id" not in session:
        flash("Your portal is pending approval. You can submit LC requests after activation.", "warning")
        return redirect(url_for("student_dashboard"))
    student_id = session["student_id"]
    student = database.query("SELECT * FROM students WHERE student_id = %s", (student_id,), fetchone=True)
    # Block if an active request already exists
    existing_requests = database.query(
        "SELECT * FROM lc_requests WHERE student_id = %s",
        (student_id,), fetchall=True,
    )
    if any(req.get("status") in ("pending", "accepted") for req in (existing_requests or [])):
        flash("You already have a pending LC request. Please wait for admin approval.", "warning")
        return redirect(url_for("student_dashboard"))

    reason = request.form.get("reason", "").strip()
    status = "accepted" if student and is_eligible(student) else "pending"
    database.query(
        "INSERT INTO lc_requests (student_id, status, reason) VALUES (%s, %s, %s)",
        (student_id, status, reason or "Student request"), commit=True,
    )
    if student and student.get("email"):
        send_email(
            to=student["email"],
            subject="LC Request Received",
            body_html=f"<p>Dear <strong>{student['name']}</strong>,</p>"
                      f"<p>Your request for a leaving certificate has been received. "
                      f"The college will verify your clearance status and contact you when the certificate is ready.</p>"
                      f"<p>Current status: <strong>{'Eligible' if student and is_eligible(student) else 'Pending clearance'}</strong></p>",
        )
    record_audit(
        user_type="student",
        user_id=session.get("student_user_id"),
        action="Submitted LC request",
        student_id=student_id,
        note=reason or "Student request",
    )
    if status == "accepted":
        flash("LC request submitted and marked as accepted. It is ready for admin approval.", "success")
    else:
        flash("LC request submitted! You will be notified once it's approved.", "success")
    return redirect(url_for("student_dashboard"))


@app.route("/student/download/<int:cert_id>")
@student_login_required
def student_download_cert(cert_id):
    if "student_id" not in session:
        abort(403)
    cert = database.query(
        "SELECT * FROM certificates WHERE certificate_id = %s", (cert_id,), fetchone=True
    )
    if not cert or cert["student_id"] != session["student_id"]:
        abort(403)
    student   = database.query(
        "SELECT * FROM students WHERE student_id = %s", (cert["student_id"],), fetchone=True
    )
    pdf_bytes = generate_certificate_pdf(student, cert)
    filename  = f"LC_{student['name'].replace(' ','_')}_{cert['certificate_number']}.pdf"
    return send_file(BytesIO(pdf_bytes), mimetype="application/pdf",
                     as_attachment=True, download_name=filename)


@app.route("/student/logout")
def student_logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("student_login"))


@app.route("/student/register", methods=["GET", "POST"])
def student_register():
    if "student_user_id" in session or "student_registration_id" in session:
        return redirect(url_for("student_dashboard"))
    if request.method == "POST":
        f = request.form
        username = f.get("username", "").strip().lower()
        password = f.get("password", "")
        confirm  = f.get("confirm_password", "")

        # Validations
        if not username or not password:
            flash("Username and password are required.", "danger")
            return render_template("student/register.html")
        if password != confirm:
            flash("Passwords do not match.", "danger")
            return render_template("student/register.html")
        if len(password) < 6:
            flash("Password must be at least 6 characters.", "danger")
            return render_template("student/register.html")

        # Check username unique across both student_users and pending registrations
        existing_user = database.query(
            "SELECT id FROM student_users WHERE username = %s", (username,), fetchone=True
        )
        existing_reg = database.query(
            "SELECT reg_id FROM student_registrations WHERE username = %s", (username,), fetchone=True
        )
        if existing_user or existing_reg:
            flash("Username already taken. Please choose another.", "danger")
            return render_template("student/register.html")

        dob_date = f.get("dob_date", "")
        dob_month = f.get("dob_month", "")
        dob_year = f.get("dob_year", "")
        dob = f"{dob_year}-{dob_month}-{dob_date}" if dob_year and dob_month and dob_date else f.get("dob", "")
        
        dept = f.get("department", "").strip()
        if dept == "Other":
            dept = f.get("other_department", "Other").strip()
            
        gap_applicable = True if f.get("gap_year_applicable") else False
        gap_years = int(f.get("gap_years", 0)) if gap_applicable and f.get("gap_years") else 0
        
        gap_cert_path = None
        if gap_applicable and 'gap_certificate' in request.files:
            file = request.files['gap_certificate']
            if file and file.filename != '' and allowed_file(file.filename):
                filename = secure_filename(file.filename)
                unique_filename = f"{uuid.uuid4().hex}_{filename}"
                file.save(os.path.join(app.config['UPLOAD_FOLDER'], unique_filename))
                gap_cert_path = f"uploads/{unique_filename}"

        try:
            reg = database.query(
                """INSERT INTO student_registrations
                   (name, father_name, mother_name, dob, gender, address,
                    course, department, admission_year, admission_type, passing_year, leaving_year,
                    leaving_date, reason_for_leaving, conduct, academic_status,
                    gap_year_applicable, gap_years, gap_certificate_path,
                    email, phone, username, password_hash)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    f["name"].strip(), f["father_name"].strip(),
                    f.get("mother_name", "").strip() or None,
                    dob, f.get("gender", ""),
                    f.get("address", "").strip() or None,
                    f["course"].strip(), dept,
                    int(f["admission_year"]), f.get("admission_type", "First Year"),
                    int(f["passing_year"]) if f.get("passing_year") else None,
                    int(f["leaving_year"]),
                    f.get("leaving_date") or None,
                    f.get("reason_for_leaving", "").strip() or None,
                    f.get("conduct", "Good"),
                    f.get("academic_status", "Regular"),
                    gap_applicable, gap_years, gap_cert_path,
                    f.get("email", "").strip() or None,
                    f.get("phone", "").strip() or None,
                    username,
                    generate_password_hash(password),
                ),
                commit=True,
                fetchone=True,
            )
            session["student_registration_id"] = reg["reg_id"] if reg else None
            session["student_username"] = username
            session["role"] = "student"
            flash("Registration submitted successfully. Your student dashboard is now available while your account waits for admin approval.", "success")
            return redirect(url_for("student_dashboard"))
        except Exception as e:
            flash(f"Registration failed: {e}", "danger")

    return render_template("student/register.html")


# ── Admin: Registration approvals ──────────────────────────────────────────────
@app.route("/registrations")
@login_required
def registrations_list():
    # Get self-registered pending students
    self_regs = database.query(
        "SELECT * FROM student_registrations ORDER BY created_at DESC",
        fetchall=True,
    ) or []
    
    # Get admin-added students
    admin_students = database.query(
        "SELECT student_id as reg_id, name, father_name, dob, email, course, department, created_at, 'admin_added' as source FROM students WHERE is_deleted = %s ORDER BY created_at DESC",
        (False,),
        fetchall=True,
    ) or []
    
    # Combine both lists (self-registered first, then admin-added)
    regs = self_regs + admin_students
    
    return render_template("registrations/list.html", regs=regs or [])

@app.route("/registrations/<int:reg_id>")
@login_required
def registrations_view(reg_id):
    reg = database.query("SELECT * FROM student_registrations WHERE reg_id = %s", (reg_id,), fetchone=True)
    if not reg:
        abort(404)
    return render_template("registrations/view.html", reg=reg)

@app.route("/registrations/<int:reg_id>/approve", methods=["POST"])
@login_required
def registrations_approve(reg_id):
    reg = database.query(
        "SELECT * FROM student_registrations WHERE reg_id = %s", (reg_id,), fetchone=True
    )
    if not reg or reg["status"] != "pending":
        flash("Registration not found or already processed.", "warning")
        return redirect(url_for("registrations_list"))

    try:
        # 1. Create student record
        database.query(
            """INSERT INTO students
               (name, father_name, mother_name, dob, gender, address,
                course, department, admission_year, admission_type, passing_year, leaving_year,
                leaving_date, reason_for_leaving, conduct, academic_status, 
                gap_year_applicable, gap_years, gap_certificate_path, email, phone)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                reg["name"], reg["father_name"], reg.get("mother_name"),
                reg["dob"], reg.get("gender"), reg.get("address"),
                reg["course"], reg["department"],
                reg["admission_year"], reg.get("admission_type", "First Year"), reg.get("passing_year"), reg["leaving_year"],
                reg.get("leaving_date"), reg.get("reason_for_leaving"),
                reg.get("conduct", "Good"), reg.get("academic_status", "Regular"),
                reg.get("gap_year_applicable", False), reg.get("gap_years", 0), reg.get("gap_certificate_path"),
                reg.get("email"), reg.get("phone"),
            ),
            commit=True,
        )
        # 2. Get new student_id
        new_student = database.query(
            "SELECT student_id FROM students WHERE name=%s ORDER BY student_id DESC LIMIT 1",
            (reg["name"],), fetchone=True,
        )
        student_id = new_student["student_id"]

        # 3. Create portal account
        database.query(
            "INSERT INTO student_users (student_id, username, password_hash, email) VALUES (%s,%s,%s,%s)",
            (student_id, reg["username"], reg["password_hash"], reg.get("email")),
            commit=True,
        )
        # 4. Create an initial LC request so clearance appears across role dashboards
        # immediately after registration approval.
        database.query(
            "INSERT INTO lc_requests (student_id, status, reason) VALUES (%s, %s, %s)",
            (student_id, "pending", "Auto-created after registration approval"),
            commit=True,
        )
        # 5. Mark registration approved
        database.query(
            "UPDATE student_registrations SET status='approved' WHERE reg_id=%s",
            (reg_id,), commit=True,
        )
        flash(f"Registration approved! Student '{reg['name']}' can now log in as '{reg['username']}'.", "success")
    except Exception as e:
        flash(f"Approval failed: {e}", "danger")

    return redirect(url_for("registrations_list"))


@app.route("/registrations/<int:reg_id>/reject", methods=["POST"])
@login_required
def registrations_reject(reg_id):
    note = request.form.get("admin_note", "").strip()
    database.query(
        "UPDATE student_registrations SET status='rejected', admin_note=%s WHERE reg_id=%s",
        (note or "Registration rejected by admin.", reg_id),
        commit=True,
    )
    flash("Registration rejected.", "info")
    return redirect(url_for("registrations_list"))


# ═══════════════════════════════════════════════════════════════════════════════
#  ERROR HANDLERS
# ═══════════════════════════════════════════════════════════════════════════════
@app.errorhandler(404)
def not_found(e):
    return render_template("404.html"), 404


@app.errorhandler(403)
def forbidden(e):
    return render_template("404.html"), 403


# ═══════════════════════════════════════════════════════════════════════════════
#  ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(debug=True, host="0.0.0.0", port=port)
