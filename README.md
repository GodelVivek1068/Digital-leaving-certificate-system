# Digital Leaving Certificate System (DLCS)

A comprehensive Flask-based web application for managing student leaving certificates with multi-role clearance workflows, QR verification, and automated email notifications.

## 📋 Overview

The **Digital Leaving Certificate System** streamlines the process of issuing leaving certificates to students by:
- Implementing a **multi-role role-based access control (RBAC)** system for different departments
- Requiring clearance sign-offs from **5 departments** (Accounts, Mess, Library, Faculty, Hostel)
- Blocking admin approval until **all clearances are complete**
- Generating **QR-verified certificates** with unique certificate numbers
- Sending **email notifications** at each workflow step
- Maintaining **audit logs** of all user actions

---

## 🏗️ Architecture

### Database Model
- **students** — Core student records with clearance status flags
- **student_users** — Student portal login credentials
- **users** — Centralized staff and admin accounts with roles and departments
- **lc_requests** — LC request workflow tracking
- **certificates** — Generated certificates with QR codes
- **student_registrations** — Pending student registrations
- **audit_logs** — Complete action history
- **admin_users** — Legacy admin accounts (migrated to `users` table)

### Role-Based Access Control (RBAC)

| Role | Access | Key Action |
|------|--------|-----------|
| **admin** | Dashboard, student/staff management, requests | Approve LC requests (final gate) |
| **accounts** | `/accounts` dashboard | Mark `fees_paid` clearance |
| **mess** | `/mess` dashboard | Mark `mess_paid` clearance |
| **library** | `/library` dashboard | Mark `library_clear` clearance |
| **faculty** | `/faculty` dashboard | Mark `faculty_approved` clearance |
| **hostel** | `/hostel` dashboard | Mark `hostel_clear` clearance |
| **student** | `/student/dashboard` | Request LC, check status |

---

## 🚀 Quick Start

### Prerequisites
- Python 3.8+
- SQLite (default) or PostgreSQL
- pip

### Installation

1. **Clone or extract the project**
   ```bash
   cd "Digital Leaving Certificate System (DLCS)"
   ```

2. **Create virtual environment** (optional but recommended)
   ```bash
   python -m venv .venv
   .venv\Scripts\activate  # Windows
   source .venv/bin/activate  # macOS/Linux
   ```

3. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

4. **Configure environment** (optional — defaults are provided)
   ```bash
   # Create .env file (or use defaults)
   FLASK_SECRET_KEY=your-secret-key
   ADMIN_USERNAME=admin
   ADMIN_PASSWORD=admin123
   DATABASE_URL=  # Leave empty for SQLite; set for PostgreSQL
   COLLEGE_NAME=JJMCOE, Jaysingpur
   ```

### MongoDB Setup

To use MongoDB as the primary datastore, add these variables to `.env`:
```bash
MONGO_URI=mongodb://localhost:27017
MONGO_DB_NAME=dlcs
```

If `MONGO_URI` is not set, the app uses a local in-memory Mongo-compatible fallback for development and validation.

5. **Run the application**
   ```bash
   python app.py
   ```
   - Application will initialize database on first run
   - Navigate to: **http://127.0.0.1:5000**

---

## 👥 Test Credentials

### Automatically Seeded on Startup

| Role | Username | Password | Email |
|------|----------|----------|-------|
| **Admin** | admin | admin123 | — |
| **Accounts** | accounts1 | accounts123 | accounts@college.edu |
| **Mess** | mess1 | mess123 | mess@college.edu |
| **Library** | library1 | library123 | library@college.edu |
| **Faculty** | faculty1 | faculty123 | faculty@college.edu |
| **Hostel** | hostel1 | hostel123 | hostel@college.edu |

**Note:** These are created automatically on first startup if they don't already exist.

---

## 📊 Workflow

### Student Registration → LC Request → Clearance → Certificate

```
1. Student Registration (/student/register)
   ↓
2. Admin Approval (/registrations)
   ↓
3. Student Portal Login (/student/login)
   ↓
4. Submit LC Request (/student/request-lc)
   ↓
5. Department Clearance (Each role completes: /accounts, /mess, etc.)
   ├─ Accounts: Mark fees_paid
   ├─ Mess: Mark mess_paid
   ├─ Library: Mark library_clear
   ├─ Faculty: Mark faculty_approved
   └─ Hostel: Mark hostel_clear (if applicable)
   ↓
6. Admin Final Approval (/requests/<id>/approve)
   ↓
7. Certificate Generated & Email Sent
   ↓
8. Student Downloads Certificate (/student/download/<cert_id>)
```

---

## 🔐 Key Features

### Multi-Role Clearance System
- Each department staff logs in separately
- Views only students pending their clearance
- Can only update their own department's clearance field
- Redirects to role-specific dashboard on login

### Role-Based Routes
```
GET  /accounts                    → Accounts dashboard
POST /accounts/approve/<student>  → Mark fees_paid
GET  /mess                        → Mess dashboard
POST /mess/approve/<student>      → Mark mess_paid
GET  /library                     → Library dashboard
POST /library/approve/<student>   → Mark library_clear
GET  /faculty                     → Faculty dashboard
POST /faculty/approve/<student>   → Mark faculty_approved
GET  /hostel                      → Hostel dashboard
POST /hostel/approve/<student>    → Mark hostel_clear
```

### Admin Approval Gating
- Admin cannot approve LC request if ANY clearance is missing
- System displays missing clearances to both admin and student
- Email sent to student listing incomplete items
- Prevents issuance of incomplete certificates

### Certificate Features
- Unique certificate numbers (auto-incremented)
- QR code embedded in PDF
- Public verification endpoint `/verify/<cert_number>`
- Download & view-only modes
- Audit trail of who generated certificate

### Audit Logging
All actions recorded with:
- User type (student, staff, admin)
- User ID & username
- Action description
- Affected student/request
- Timestamp

---

## 📁 Directory Structure

```
Digital Leaving Certificate System (DLCS)/
├── app.py                     # Main Flask application
├── db.py                      # Database connection & schema
├── config.py                  # Configuration & environment
├── pdf_generator.py           # Certificate PDF generation
├── database.sql               # PostgreSQL schema reference
├── requirements.txt           # Python dependencies
├── lc.db                      # SQLite database (auto-created)
├── Procfile                   # Heroku/Railway deployment
├── static/
│   ├── css/
│   │   └── style.css          # Application styling
│   ├── js/
│   │   └── main.js            # Frontend scripts
│   ├── img/                   # College logos/images
│   └── uploads/               # Student document uploads
└── templates/
    ├── base.html              # Navigation & layout
    ├── login.html             # Admin/staff login
    ├── dashboard.html         # Admin dashboard
    ├── verify.html            # QR verification page
    ├── forgot_password.html   # Password reset
    ├── staff/
    │   ├── login.html         # Staff login page
    │   ├── dashboard.html     # Clearance update interface
    │   ├── list.html          # Staff user management
    │   └── add.html           # Add staff user form
    ├── student/
    │   ├── login.html         # Student login
    │   ├── register.html      # Student registration
    │   └── dashboard.html     # Student portal
    ├── students/
    │   ├── list.html          # Student management list
    │   ├── add.html           # Add student form
    │   ├── edit.html          # Edit student form
    │   └── view.html          # Student details
    ├── certificates/
    │   └── list.html          # Issued certificates
    ├── requests/
    │   └── list.html          # LC requests (admin)
    └── registrations/
        ├── list.html          # Pending registrations
        └── view.html          # Registration details
```

---

## 🔌 Core API Endpoints

### Authentication
- `GET/POST /login` — Admin login
- `GET/POST /staff/login` — Staff login
- `GET/POST /student/login` — Student login
- `GET/POST /student/register` — Student registration
- `GET/POST /forgot-password` — Password reset
- `GET /logout` — Logout

### Admin Dashboard
- `GET /dashboard` — Admin metrics
- `POST /students/add` — Add student
- `POST /students/<id>/edit` — Edit student
- `GET /students/<id>` — View student
- `POST /students/<id>/delete` — Delete student
- `POST /students/<id>/create-portal` — Create student portal account

### Staff Clearance
- `GET /<role>` — Department dashboard (accounts, mess, library, faculty, hostel)
- `POST /<role>/approve/<student_id>` — Mark clearance complete

### LC Requests
- `GET /requests` — View all LC requests (admin)
- `POST /requests/<id>/approve` — Admin approve LC request
- `POST /requests/<id>/reject` — Admin reject LC request

### Student Portal
- `GET /student/dashboard` — Student LC status
- `POST /student/request-lc` — Submit LC request
- `GET /student/download/<cert_id>` — Download certificate

### Certificates
- `GET /certificates` — All issued certificates (admin)
- `POST /certificates/generate/<student_id>` — Generate certificate (admin)
- `GET /certificates/download/<cert_id>` — View certificate
- `GET /verify/<cert_number>` — Public QR verification

### Staff Management
- `GET /staff/users` — Staff list (admin)
- `POST /staff/users/add` — Add staff user (admin)
- `POST /staff/users/<id>/delete` — Delete staff user (admin)

### Registration Management
- `GET /registrations` — Pending registrations (admin)
- `GET /registrations/<id>` — View registration
- `POST /registrations/<id>/approve` — Approve registration (admin)
- `POST /registrations/<id>/reject` — Reject registration (admin)

---

## ⚙️ Configuration

### Environment Variables (.env)
```
FLASK_SECRET_KEY=your-random-secret-key
ADMIN_USERNAME=admin
ADMIN_PASSWORD=admin123
DATABASE_URL=  # PostgreSQL URL (empty = SQLite)
COLLEGE_NAME=JJMCOE, Jaysingpur
COLLEGE_ADDRESS=Jaysingpur, Maharashtra - 416101
PRINCIPAL_NAME=Dr. P. R. Bamane
APP_BASE_URL=http://127.0.0.1:5000

# Email configuration (optional)
MAIL_ENABLED=false
MAIL_SERVER=smtp.gmail.com
MAIL_PORT=587
MAIL_USE_TLS=true
MAIL_USERNAME=your-email@gmail.com
MAIL_PASSWORD=your-app-password
MAIL_DEFAULT_SENDER=DLCS <noreply@college.edu>
```

### Database Selection
- **SQLite (Default):** Set `DATABASE_URL=""` or leave blank → Uses `lc.db`
- **PostgreSQL:** Set `DATABASE_URL="postgresql://user:pass@localhost/dlcs_db"`

---

## 📧 Email Notifications

When configured, the system sends automated emails:
- **Student clearance update** — When staff marks clearance complete
- **LC request confirmation** — When student submits request
- **LC approval** — When admin approves request with certificate link
- **LC rejection** — When admin rejects request with reason
- **Password reset** — Temporary password sent

To enable: Set `MAIL_ENABLED=true` and configure SMTP credentials in `.env`

---

## 🧪 Testing Workflow

### Test Sequence
1. **Login as admin** (admin / admin123)
2. **Add a test student** via `/students/add`
3. **Create student portal account** for the student
4. **Login as student** and submit LC request
5. **Login as accounts staff** (accounts1 / accounts123)
6. **Mark fees paid** on student dashboard
7. **Repeat for other departments** (mess, library, faculty)
8. **Login as admin** and approve LC request
9. **Login as student** and download certificate

### Verification Checklist
- [ ] Each role sees only pending students for their department
- [ ] Staff can only update their own clearance field
- [ ] Admin cannot approve until all clearances complete
- [ ] Certificate generated with unique number
- [ ] QR code works on `/verify/<cert_number>`
- [ ] Audit logs record all actions
- [ ] Emails sent (if configured)

---

## 🚢 Deployment

### Heroku/Railway
1. Push code to Git:
   ```bash
   git add .
   git commit -m "Deploy DLCS"
   git push heroku main
   ```

2. Set environment variables on platform dashboard:
   ```
   FLASK_SECRET_KEY=<random-key>
   DATABASE_URL=<postgresql-url>
   ADMIN_PASSWORD=<secure-password>
   ```

3. App uses `Procfile` for startup:
   ```
   web: gunicorn app:app
   ```

---

## 🐛 Troubleshooting

| Issue | Solution |
|-------|----------|
| "ModuleNotFoundError" | Run `pip install -r requirements.txt` |
| Database errors | Delete `lc.db` and restart app to reinitialize |
| Staff routes return 403 | Ensure logged-in role matches route (e.g., accounts staff access `/accounts`) |
| Emails not sending | Verify `MAIL_ENABLED=true` and SMTP credentials in `.env` |
| Admin cannot approve | Check if all 5 clearances marked — admin approval blocked until complete |

---

## 📝 License & Credits

- **Built with:** Flask, SQLAlchemy, ReportLab, Flask-Mail
- **QR Codes:** qrcode library with Pillow
- **PDF Generation:** ReportLab
- **Deployment:** Gunicorn + Railway/Heroku

---

## 📞 Support

For issues or questions:
1. Check **Troubleshooting** section above
2. Review audit logs at database level
3. Enable Flask debug mode: `app.run(debug=True)`
4. Check terminal output for error messages
