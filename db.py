import os
import re
from datetime import datetime

from pymongo import MongoClient, ReturnDocument

from config import MONGO_DB_NAME, MONGO_URI


_client = None
_db = None


class _MemoryCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, sort_spec):
        for key, direction in reversed(sort_spec):
            reverse = direction < 0
            self._docs.sort(key=lambda item: item.get(key), reverse=reverse)
        return self

    def skip(self, amount):
        self._docs = self._docs[amount:]
        return self

    def limit(self, amount):
        self._docs = self._docs[:amount]
        return self

    def __iter__(self):
        return iter(self._docs)


class _MemoryCollection:
    def __init__(self):
        self.docs = []

    def create_index(self, *args, **kwargs):
        return None

    def _matches(self, doc, filter_doc):
        for key, expected in filter_doc.items():
            value = doc.get(key)
            if isinstance(expected, dict) and "$in" in expected:
                if value not in expected["$in"]:
                    return False
            elif isinstance(expected, dict) and "$or" in expected:
                if not any(self._matches(doc, clause) for clause in expected["$or"]):
                    return False
            else:
                if value != expected:
                    return False
        return True

    def find_one(self, filter_doc=None, projection=None):
        filter_doc = filter_doc or {}
        for doc in self.docs:
            if self._matches(doc, filter_doc):
                return dict(doc)
        return None

    def find(self, filter_doc=None):
        filter_doc = filter_doc or {}
        return _MemoryCursor([dict(doc) for doc in self.docs if self._matches(doc, filter_doc)])

    def insert_one(self, document):
        self.docs.append(dict(document))
        return None

    def delete_one(self, filter_doc):
        for index, doc in enumerate(self.docs):
            if self._matches(doc, filter_doc):
                del self.docs[index]
                break

    def count_documents(self, filter_doc):
        return sum(1 for doc in self.docs if self._matches(doc, filter_doc or {}))

    def update_one(self, filter_doc, update_doc, upsert=False):
        for doc in self.docs:
            if self._matches(doc, filter_doc):
                if "$set" in update_doc:
                    doc.update(update_doc["$set"])
                if "$inc" in update_doc:
                    for key, value in update_doc["$inc"].items():
                        doc[key] = doc.get(key, 0) + value
                return None
        if upsert:
            new_doc = dict(filter_doc)
            if "$setOnInsert" in update_doc:
                new_doc.update(update_doc["$setOnInsert"])
            self.docs.append(new_doc)
        return None

    def update_many(self, filter_doc, update_doc):
        if isinstance(update_doc, list):
            for doc in self.docs:
                if self._matches(doc, filter_doc):
                    for stage in update_doc:
                        if "$set" in stage:
                            for key, value in stage["$set"].items():
                                doc[key] = doc.get(value[1:], None) if isinstance(value, str) and value.startswith("$") else value
        else:
            for doc in self.docs:
                if self._matches(doc, filter_doc):
                    if "$set" in update_doc:
                        doc.update(update_doc["$set"])

    def find_one_and_update(self, filter_doc, update_doc, upsert=False, return_document=None):
        doc = self.find_one(filter_doc)
        if doc:
            self.update_one(filter_doc, update_doc, upsert=upsert)
            return self.find_one(filter_doc)
        if upsert:
            new_doc = dict(filter_doc)
            if "$setOnInsert" in update_doc:
                new_doc.update(update_doc["$setOnInsert"])
            if "$inc" in update_doc:
                for key, value in update_doc["$inc"].items():
                    new_doc[key] = new_doc.get(key, 0) + value
            self.docs.append(new_doc)
            return dict(new_doc)
        return None


class _MemoryDB:
    def __init__(self):
        self._collections = {}
        self.client = self

    def __getitem__(self, name):
        if name not in self._collections:
            self._collections[name] = _MemoryCollection()
        return self._collections[name]

    def __getattr__(self, name):
        return self.__getitem__(name)

    @property
    def admin(self):
        return self

    def command(self, *args, **kwargs):
        return None


def _now_iso():
    return datetime.utcnow().isoformat(timespec="seconds") + "Z"


def _normalize_boolean(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    if isinstance(value, str):
        return value.lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _get_db():
    global _client, _db
    if _db is None:
        mongo_uri = MONGO_URI or os.getenv("MONGO_URI")
        if not mongo_uri:
            _client = _MemoryDB()
            _db = _client
        else:
            _client = MongoClient(mongo_uri)
            _db = _client[MONGO_DB_NAME or os.getenv("MONGO_DB_NAME", "dlcs")]
    return _db


def _collection(name):
    return _get_db()[name]


def _ensure_counters():
    counters = _collection("counters")
    for name in [
        "users", "students", "certificates", "student_users",
        "lc_requests", "student_registrations", "audit_logs",
        "certificates_number"
    ]:
        counters.update_one({"_id": name}, {"$setOnInsert": {"seq": 0}}, upsert=True)


def _next_sequence(name):
    doc = _collection("counters").find_one_and_update(
        {"_id": name},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return int(doc["seq"])


def _doc_id_field(name):
    return {
        "users": "id",
        "students": "student_id",
        "certificates": "certificate_id",
        "student_users": "id",
        "lc_requests": "request_id",
        "student_registrations": "reg_id",
        "audit_logs": "log_id",
    }.get(name, "id")


def _public_doc(collection_name, doc):
    if not doc:
        return None
    result = dict(doc)
    result.pop("_id", None)
    return result


def _find_one(collection_name, filter_doc, projection=None, sort=None):
    cursor = _collection(collection_name).find_one(filter_doc, projection)
    return _public_doc(collection_name, cursor)


def _find_many(collection_name, filter_doc, sort=None, limit=None, skip=None):
    cursor = _collection(collection_name).find(filter_doc)
    if sort:
        cursor = cursor.sort(sort)
    if skip:
        cursor = cursor.skip(skip)
    if limit:
        cursor = cursor.limit(limit)
    return [_public_doc(collection_name, doc) for doc in cursor]


def _student_filter_from_where(params, include_deleted=True, include_search=False):
    # Helper for the small subset of WHERE clauses the app uses.
    filter_doc = {}
    if include_deleted:
        filter_doc["is_deleted"] = _normalize_boolean(params[0])
    return filter_doc


class _MongoCursor:
    def __init__(self, docs=None, lastrowid=None):
        self._docs = docs or []
        self.lastrowid = lastrowid

    def fetchone(self):
        return self._docs[0] if self._docs else None

    def fetchall(self):
        return self._docs


class _MongoConnection:
    def cursor(self, *args, **kwargs):
        return self

    def execute(self, *args, **kwargs):
        raise NotImplementedError("Direct SQL execution is not supported with MongoDB backend")

    def commit(self):
        return None

    def close(self):
        return None

    def fetchone(self):
        return None

    def fetchall(self):
        return []


def get_connection():
    """Compatibility shim for legacy call sites."""
    _get_db()
    return _MongoConnection(), "mongo"


def _seed_indexes():
    db = _get_db()
    db.users.create_index([("username", 1), ("role", 1)], unique=True)
    db.students.create_index([("student_id", 1)], unique=True)
    db.certificates.create_index([("certificate_number", 1)], unique=True)
    db.student_users.create_index([("username", 1)], unique=True)
    db.student_users.create_index([("student_id", 1)], unique=True)
    db.lc_requests.create_index([("student_id", 1), ("status", 1)])
    db.student_registrations.create_index([("username", 1)], unique=True)


def init_db():
    _ensure_counters()
    _seed_indexes()


def _insert_one(collection_name, document):
    document = dict(document)
    id_field = _doc_id_field(collection_name)
    document[id_field] = _next_sequence(collection_name)
    document.setdefault("created_at", _now_iso())
    document.setdefault("updated_at", _now_iso())
    _collection(collection_name).insert_one(document)
    return document[id_field]


def _update_many(collection_name, filter_doc, update_doc):
    _collection(collection_name).update_many(filter_doc, update_doc)


def _count(collection_name, filter_doc):
    return _collection(collection_name).count_documents(filter_doc)


def _student_matches_search(student, like):
    terms = [student.get("name", ""), student.get("course", ""), student.get("department", "")]
    needle = like.lower().strip("%")
    return any(needle in str(term).lower() for term in terms)


def _student_sort_docs(docs):
    return sorted(docs, key=lambda item: item.get("student_id", 0), reverse=True)


def _join_students_with_certs(cert_docs):
    joined = []
    for cert in cert_docs:
        student = _collection("students").find_one({"student_id": cert["student_id"]})
        if student:
            row = dict(cert)
            # provide both `student_name` and `name` for templates and callers
            row["student_name"] = student.get("name")
            row["name"] = student.get("name")
            row["course"] = student.get("course")
            row["department"] = student.get("department")
            joined.append(row)
    return joined


def _join_requests_with_students(req_docs):
    joined = []
    for req in req_docs:
        student = _collection("students").find_one({"student_id": req["student_id"]})
        if student:
            row = dict(req)
            row["student_name"] = student.get("name")
            row["course"] = student.get("course")
            row["department"] = student.get("department")
            joined.append(row)
    return joined


def _student_clearance_filter(query_type, params):
    # The app only uses a fixed set of student queries; handle them explicitly.
    if query_type == "by_deleted_only":
        return {"is_deleted": _normalize_boolean(params[0])}
    if query_type == "by_deleted_and_name_course_department_search":
        return {"is_deleted": _normalize_boolean(params[0])}
    return {}


def query(sql, params=(), fetchone=False, fetchall=False, commit=False, one=False):
    """MongoDB-backed query adapter for the app's existing SQL call sites."""
    if one:
        fetchone = True

    _ensure_counters()
    sql_norm = " ".join(sql.strip().split())
    sql_lower = sql_norm.lower()
    params = tuple(params or ())

    result = None

    # USERS
    if sql_lower == "select id from users where username = %s and role = %s":
        user = _find_one("users", {"username": params[0], "role": params[1]})
        result = {"id": user["id"]} if user else None
    elif sql_lower == "select * from users where username = %s and role in ('accounts','mess','library','faculty','hostel')":
        user = _find_one("users", {"username": params[0], "role": {"$in": ["accounts", "mess", "library", "faculty", "hostel"]}})
        result = user
    elif sql_lower == "select * from users where id = %s":
        result = _find_one("users", {"id": params[0]})
    elif sql_lower == "select * from users where username = %s and role = %s":
        result = _find_one("users", {"username": params[0], "role": params[1]})
    elif sql_lower == "select * from users where username = %s":
        result = _find_one("users", {"username": params[0]})
    elif sql_lower.startswith("insert into users"):
        if len(params) == 4:
            user_doc = {
                "username": params[0],
                "password_hash": params[1],
                "email": None,
                "role": params[2],
                "department_name": params[3],
            }
        else:
            user_doc = {
                "username": params[0],
                "password_hash": params[1],
                "email": params[2],
                "role": params[3],
                "department_name": params[4],
            }
        user_id = _insert_one("users", user_doc)
        result = None
        if fetchone:
            result = {"id": user_id}
    elif sql_lower.startswith("delete from users where id = %s"):
        _collection("users").delete_one({"id": params[0]})
    elif "from users where role in" in sql_lower:
        # Handle queries like: SELECT * FROM users WHERE role IN ('accounts','mess',...) ORDER BY created_at DESC
        # Extract roles from the SQL string literal
        roles_match = re.search(r"role\s+in\s*\(([^)]+)\)", sql_norm, re.IGNORECASE)
        if roles_match:
            raw = roles_match.group(1)
            # split by comma and strip quotes/spaces
            roles = [r.strip().strip("'\"") for r in raw.split(",")]
        else:
            roles = []
        sort_desc = "order by created_at desc" in sql_lower
        limit_match = re.search(r"limit\s+(\d+)", sql_lower)
        limit = int(limit_match.group(1)) if limit_match else None
        docs = _find_many("users", {"role": {"$in": roles}} , sort=[("created_at", -1)] if sort_desc else None, limit=limit)
        result = docs

    # STUDENT USERS
    elif sql_lower == "select id, email from student_users where username = %s":
        doc = _find_one("student_users", {"username": params[0]})
        result = {"id": doc["id"], "email": doc.get("email")} if doc else None
    elif sql_lower == "select id from student_users where username = %s":
        doc = _find_one("student_users", {"username": params[0]})
        result = {"id": doc["id"]} if doc else None
    elif sql_lower == "select id from student_users where student_id = %s":
        doc = _find_one("student_users", {"student_id": params[0]})
        result = {"id": doc["id"]} if doc else None
    elif sql_lower == "select * from student_users where username = %s":
        result = _find_one("student_users", {"username": params[0]})
    elif sql_lower.startswith("insert into student_users"):
        user_id = _insert_one("student_users", {
            "student_id": params[0],
            "username": params[1],
            "password_hash": params[2],
            "email": params[3],
        })
        if fetchone:
            result = {"id": user_id}
    elif sql_lower.startswith("update student_users set password_hash = %s where id = %s"):
        _collection("student_users").update_one({"id": params[1]}, {"$set": {"password_hash": params[0], "updated_at": _now_iso()}})

    # STUDENTS
    elif sql_lower == "select * from students where student_id = %s and is_deleted = %s":
        result = _find_one("students", {"student_id": params[0], "is_deleted": _normalize_boolean(params[1])})
    elif sql_lower == "select * from students where student_id = %s":
        result = _find_one("students", {"student_id": params[0]})
    elif sql_lower == "select count(*) as cnt from students where is_deleted = %s":
        result = {"cnt": _count("students", {"is_deleted": _normalize_boolean(params[0])})}
    elif sql_lower == "select count(*) as cnt from students where is_deleted=%s and fees_paid=%s":
        result = {"cnt": _count("students", {"is_deleted": _normalize_boolean(params[0]), "fees_paid": _normalize_boolean(params[1])})}
    elif sql_lower == "select count(*) as cnt from students where is_deleted=%s and mess_paid=%s":
        result = {"cnt": _count("students", {"is_deleted": _normalize_boolean(params[0]), "mess_paid": _normalize_boolean(params[1])})}
    elif sql_lower == "select count(*) as cnt from students where is_deleted=%s and library_clear=%s":
        result = {"cnt": _count("students", {"is_deleted": _normalize_boolean(params[0]), "library_clear": _normalize_boolean(params[1])})}
    elif sql_lower == "select count(*) as cnt from students where is_deleted=%s and faculty_approved=%s":
        result = {"cnt": _count("students", {"is_deleted": _normalize_boolean(params[0]), "faculty_approved": _normalize_boolean(params[1])})}
    elif sql_lower == "select count(*) as cnt from students where is_deleted=%s and is_hosteller=%s and hostel_clear=%s":
        result = {"cnt": _count("students", {"is_deleted": _normalize_boolean(params[0]), "is_hosteller": _normalize_boolean(params[1]), "hostel_clear": _normalize_boolean(params[2])})}
    elif sql_lower.startswith("select * from students where is_deleted = %s order by student_id desc limit %s offset %s"):
        docs = [doc for doc in _find_many("students", {"is_deleted": _normalize_boolean(params[0])}, sort=[("student_id", -1)])]
        result = docs[params[2]:params[2] + params[1]]
    elif sql_lower.startswith("select student_id from students where name=%s order by student_id desc limit 1"):
        docs = _find_many("students", {"name": params[0]}, sort=[("student_id", -1)], limit=1)
        result = {"student_id": docs[0]["student_id"]} if docs else None
    elif "select student_id as reg_id" in sql_lower and "from students" in sql_lower and "admin_added" in sql_lower:
        # Query for admin-added students with aliased fields and source marker
        docs = _find_many("students", {"is_deleted": _normalize_boolean(params[0])}, sort=[("created_at", -1)])
        result = [
            {
                "reg_id": doc.get("student_id"),
                "name": doc.get("name"),
                "father_name": doc.get("father_name"),
                "dob": doc.get("dob"),
                "email": doc.get("email"),
                "course": doc.get("course"),
                "department": doc.get("department"),
                "created_at": doc.get("created_at"),
                "source": "admin_added"
            }
            for doc in docs
        ]
    elif sql_lower.startswith("select * from students where is_deleted = %s and (lower(name) like %s or lower(course) like %s or lower(department) like %s)"):
        all_docs = _find_many("students", {"is_deleted": _normalize_boolean(params[0])}, sort=[("student_id", -1)])
        needle = params[1].lower().strip("%")
        filtered = [doc for doc in all_docs if needle in str(doc.get("name", "")).lower() or needle in str(doc.get("course", "")).lower() or needle in str(doc.get("department", "")).lower()]
        result = filtered[params[4]:params[4] + params[3]]
    elif sql_lower.startswith("select count(*) as cnt from students where is_deleted = %s and (lower(name) like %s or lower(course) like %s or lower(department) like %s)"):
        all_docs = _find_many("students", {"is_deleted": _normalize_boolean(params[0])}, sort=[("student_id", -1)])
        needle = params[1].lower().strip("%")
        filtered = [doc for doc in all_docs if needle in str(doc.get("name", "")).lower() or needle in str(doc.get("course", "")).lower() or needle in str(doc.get("department", "")).lower()]
        result = {"cnt": len(filtered)}
    elif sql_lower.startswith("select * from students where is_deleted = %s"):
        result = _find_many("students", {"is_deleted": _normalize_boolean(params[0])}, sort=[("student_id", -1)])
    elif sql_lower.startswith("select count(*) as cnt from students where is_deleted = %s and (fees_paid = %s or mess_paid = %s or library_clear = %s or faculty_approved = %s or (is_hosteller = %s and hostel_clear = %s))"):
        docs = _find_many("students", {"is_deleted": _normalize_boolean(params[0])}, sort=[("student_id", -1)])
        filtered = [
            doc for doc in docs
            if (not _normalize_boolean(doc.get("fees_paid")))
            or (not _normalize_boolean(doc.get("mess_paid")))
            or (not _normalize_boolean(doc.get("library_clear")))
            or (not _normalize_boolean(doc.get("faculty_approved")))
            or (_normalize_boolean(doc.get("is_hosteller")) and not _normalize_boolean(doc.get("hostel_clear")))
        ]
        result = {"cnt": len(filtered)}
    elif sql_lower.startswith("insert into students"):
        student_doc = {
            "name": params[0],
            "father_name": params[1],
            "mother_name": params[2],
            "dob": params[3],
            "gender": params[4],
            "address": params[5],
            "course": params[6],
            "department": params[7],
            "admission_year": params[8],
            "admission_type": params[9],
            "passing_year": params[10],
            "leaving_year": params[11],
            "leaving_date": params[12],
            "reason_for_leaving": params[13],
            "conduct": params[14],
            "academic_status": params[15],
            "gap_year_applicable": _normalize_boolean(params[16]),
            "gap_years": params[17],
            "gap_certificate_path": params[18],
            "email": params[19],
            "phone": params[20],
            "is_deleted": False,
            "fees_paid": False,
            "mess_paid": False,
            "library_clear": False,
            "faculty_approved": False,
            "is_hosteller": False,
            "hostel_clear": False,
        }
        student_id = _insert_one("students", student_doc)
        if fetchone:
            result = {"student_id": student_id}
    elif sql_lower.startswith("update students set") and "where student_id = %s" in sql_lower:
        student_id = params[-1]
        student = _collection("students").find_one({"student_id": student_id})
        if student:
            # Map known UPDATE statement shapes from the app.
            if "set fees_paid = %s" in sql_lower or "set mess_paid = %s" in sql_lower or "set library_clear = %s" in sql_lower or "set faculty_approved = %s" in sql_lower or "set hostel_clear = %s" in sql_lower:
                field = re.search(r"set ([a-z_]+) = %s", sql_lower).group(1)
                _collection("students").update_one({"student_id": student_id}, {"$set": {field: _normalize_boolean(params[0]), "updated_at": _now_iso()}})
            else:
                update_fields = {
                    "name": params[0], "father_name": params[1], "mother_name": params[2], "dob": params[3],
                    "gender": params[4], "address": params[5], "course": params[6], "department": params[7],
                    "admission_year": params[8], "admission_type": params[9], "passing_year": params[10],
                    "leaving_year": params[11], "leaving_date": params[12], "reason_for_leaving": params[13],
                    "conduct": params[14], "academic_status": params[15], "gap_year_applicable": _normalize_boolean(params[16]),
                    "gap_years": params[17], "gap_certificate_path": params[18], "email": params[19], "phone": params[20],
                }
                _collection("students").update_one({"student_id": student_id}, {"$set": {**update_fields, "updated_at": _now_iso()}})
    elif sql_lower.startswith("update students set is_deleted = %s where student_id = %s"):
        _collection("students").update_one({"student_id": params[1]}, {"$set": {"is_deleted": _normalize_boolean(params[0]), "updated_at": _now_iso()}})
    elif sql_lower.startswith("update student_registrations set status='approved' where reg_id=%s"):
        _collection("student_registrations").update_one({"reg_id": params[0]}, {"$set": {"status": "approved", "updated_at": _now_iso()}})
    elif sql_lower.startswith("update student_registrations set status='rejected', admin_note=%s where reg_id=%s"):
        _collection("student_registrations").update_one({"reg_id": params[1]}, {"$set": {"status": "rejected", "admin_note": params[0], "updated_at": _now_iso()}})
    elif sql_lower.startswith("update students set faculty_approved = staff_signed"):
        _collection("students").update_many({}, [{"$set": {"faculty_approved": "$staff_signed"}}])

    # CERTIFICATES
    elif sql_lower.startswith("insert into certificates"):
        cert_id = _insert_one("certificates", {
            "student_id": params[0],
            "certificate_number": params[1],
            "issue_date": params[2],
            "generated_by": params[3],
        })
        if fetchone:
            result = {"certificate_id": cert_id}
    elif sql_lower == "select * from certificates where certificate_id = %s":
        result = _find_one("certificates", {"certificate_id": params[0]})
    elif sql_lower == "select * from certificates where student_id = %s order by created_at desc":
        result = _find_many("certificates", {"student_id": params[0]}, sort=[("created_at", -1)])
    elif sql_lower == "select * from certificates where certificate_number = %s":
        result = _find_one("certificates", {"certificate_number": params[0]})
    elif sql_lower == "select count(*) as cnt from certificates":
        result = {"cnt": _count("certificates", {})}
    elif sql_lower.startswith("select c.*, s.name as student_name, s.course, s.department from certificates c join students s on c.student_id = s.student_id order by c.created_at desc limit 5"):
        result = _join_students_with_certs(_find_many("certificates", {}, sort=[("created_at", -1)], limit=5))
    elif sql_lower.startswith("select c.*, s.name as student_name, s.course, s.department from certificates c join students s on c.student_id = s.student_id order by c.created_at desc"):
        result = _join_students_with_certs(_find_many("certificates", {}, sort=[("created_at", -1)]))
    elif "from certificates c join students s on c.student_id = s.student_id" in sql_lower:
        # Generic handler for certificate->student JOIN queries. Support optional ORDER BY and LIMIT
        limit_match = re.search(r"limit\s+(\d+)", sql_lower)
        limit = int(limit_match.group(1)) if limit_match else None
        if "order by c.created_at desc" in sql_lower:
            docs = _find_many("certificates", {}, sort=[("created_at", -1)], limit=limit)
        else:
            docs = _find_many("certificates", {}, limit=limit)
        result = _join_students_with_certs(docs)

    # LC REQUESTS
    elif sql_lower.startswith("insert into lc_requests"):
        status = "pending"
        reason = None
        admin_note = None
        certificate_id = None
        if len(params) == 2:
            reason = params[1]
        elif len(params) >= 3:
            status = params[1] or "pending"
            reason = params[2]
            admin_note = params[3] if len(params) > 3 else None
            certificate_id = params[4] if len(params) > 4 else None
        req_id = _insert_one("lc_requests", {
            "student_id": params[0],
            "status": status,
            "reason": reason,
            "admin_note": admin_note,
            "certificate_id": certificate_id,
        })
        if fetchone:
            result = {"request_id": req_id}
    elif sql_lower == "select * from lc_requests where request_id = %s":
        result = _find_one("lc_requests", {"request_id": params[0]})
    elif sql_lower == "select request_id from lc_requests where student_id=%s and status='pending'":
        doc = _find_one("lc_requests", {"student_id": params[0], "status": "pending"})
        result = {"request_id": doc["request_id"]} if doc else None
    elif sql_lower == "select * from lc_requests where student_id = %s and status = %s":
        result = _find_many("lc_requests", {"student_id": params[0], "status": params[1]})
    elif sql_lower.startswith("select r.*, c.certificate_number from lc_requests r left join certificates c on r.certificate_id = c.certificate_id where r.student_id = %s order by r.created_at desc"):
        docs = _find_many("lc_requests", {"student_id": params[0]}, sort=[("created_at", -1)])
        joined = []
        for req in docs:
            row = dict(req)
            cert_num = None
            cert_id = req.get("certificate_id")
            if cert_id is not None:
                cert = _collection("certificates").find_one({"certificate_id": cert_id})
                if cert:
                    cert_num = cert.get("certificate_number")
            row["certificate_number"] = cert_num
            joined.append(row)
        result = joined
    elif sql_lower == "select * from lc_requests where student_id = %s":
        result = _find_many("lc_requests", {"student_id": params[0]})
    elif sql_lower == "select count(*) as cnt from lc_requests":
        result = {"cnt": _count("lc_requests", {})}
    elif sql_lower == "select count(*) as cnt from lc_requests where status = %s":
        status_filter = params[0]
        result = {"cnt": _count("lc_requests", {"status": status_filter})}
    elif sql_lower.startswith("select r.*, s.name as student_name, s.course, s.department from lc_requests r join students s on r.student_id = s.student_id order by r.created_at desc"):
        docs = _find_many("lc_requests", {}, sort=[("created_at", -1)])
        for doc in docs:
            if doc.get("status") not in ("pending", "accepted", "approved", "rejected"):
                doc["status"] = "pending"
        result = _join_requests_with_students(docs)
    elif sql_lower.startswith("update lc_requests set status='approved', certificate_id=%s where request_id=%s"):
        _collection("lc_requests").update_one({"request_id": params[1]}, {"$set": {"status": "approved", "certificate_id": params[0], "updated_at": _now_iso()}})
    elif sql_lower.startswith("update lc_requests set status = %s, admin_note = %s where request_id = %s"):
        _collection("lc_requests").update_one({"request_id": params[2]}, {"$set": {"status": params[0], "admin_note": params[1], "updated_at": _now_iso()}})

    # REGISTRATIONS
    elif sql_lower.startswith("insert into student_registrations"):
        reg_id = _insert_one("student_registrations", {
            "name": params[0], "father_name": params[1], "mother_name": params[2], "dob": params[3],
            "gender": params[4], "address": params[5], "course": params[6], "department": params[7],
            "admission_year": params[8], "admission_type": params[9], "passing_year": params[10], "leaving_year": params[11],
            "leaving_date": params[12], "reason_for_leaving": params[13], "conduct": params[14], "academic_status": params[15],
            "gap_year_applicable": _normalize_boolean(params[16]), "gap_years": params[17], "gap_certificate_path": params[18],
            "email": params[19], "phone": params[20], "username": params[21], "password_hash": params[22],
            "status": "pending", "admin_note": None,
        })
        if fetchone:
            result = {"reg_id": reg_id}
    elif sql_lower == "select id from student_users where student_id = %s":
        doc = _find_one("student_users", {"student_id": params[0]})
        result = {"id": doc["id"]} if doc else None
    elif sql_lower == "select reg_id from student_registrations where username = %s":
        doc = _find_one("student_registrations", {"username": params[0]})
        result = {"reg_id": doc["reg_id"]} if doc else None
    elif sql_lower == "select * from student_registrations order by created_at desc":
        result = _find_many("student_registrations", {}, sort=[("created_at", -1)])
    elif sql_lower == "select * from student_registrations where reg_id = %s":
        result = _find_one("student_registrations", {"reg_id": params[0]})
    elif sql_lower == "select * from student_registrations where username = %s":
        result = _find_one("student_registrations", {"username": params[0]})
    elif sql_lower.startswith("update student_registrations set status = %s, admin_note = %s where reg_id = %s"):
        _collection("student_registrations").update_one({"reg_id": params[2]}, {"$set": {"status": params[0], "admin_note": params[1], "updated_at": _now_iso()}})

    # AUDIT LOGS
    elif sql_lower.startswith("insert into audit_logs"):
        _insert_one("audit_logs", {
            "user_type": params[0], "user_id": params[1], "action": params[2], "student_id": params[3],
            "request_id": params[4], "note": params[5],
        })

    else:
        raise NotImplementedError(f"MongoDB adapter does not yet support query: {sql_norm}")

    if fetchone and isinstance(result, list):
        result = result[0] if result else None

    if commit:
        pass

    return result


def next_cert_number(conn, db_type):
    seq = _next_sequence("certificates_number")
    return f"LC-{1000 + seq}"