import json
import os
import sqlite3
import tempfile
import unittest

os.environ["DATABASE_URL"] = ""
os.environ["ADMIN_PASSWORD"] = "test-admin-password"
os.environ["SECRET_KEY"] = "test-session-secret-key"
os.environ["INSTITUTION_NAME"] = "Stech"
_db_file = tempfile.NamedTemporaryFile(prefix="madrasa-test-", suffix=".db", delete=False)
_db_file.close()
os.environ["DB_PATH"] = _db_file.name

import app as madrasa


class MadrasaAppTests(unittest.TestCase):
    def setUp(self):
        madrasa.FAILS.clear()
        connection = sqlite3.connect(madrasa.DB_PATH)
        connection.execute("PRAGMA foreign_keys = ON")
        for table in ("messages", "attendance", "attendance_sessions", "teacher_classes", "students", "teachers", "classes"):
            connection.execute(f"DELETE FROM {table}")
        connection.commit()
        connection.close()
        self.client = madrasa.app.test_client()

    @classmethod
    def tearDownClass(cls):
        for suffix in ("", "-shm", "-wal"):
            try:
                os.remove(madrasa.DB_PATH + suffix)
            except FileNotFoundError:
                pass

    def call_api(self, path, method="GET", data=None):
        headers = {"X-Requested-With": "fetch"} if method != "GET" else {}
        return self.client.open(path, method=method, json=data, headers=headers)

    def login(self, role, username="", password=""):
        return self.call_api("/api/login", "POST", {
            "role": role, "username": username, "password": password
        })

    def add_student(self, class_id, admission_no, name, roll_no, father_name="", mother_name="", occupation=""):
        return self.call_api("/api/students", "POST", {
            "admission_no": admission_no,
            "name": name,
            "dob": "2012-08-15",
            "father_name": father_name,
            "mother_name": mother_name,
            "occupation": occupation,
            "class_id": class_id,
            "roll_no": roll_no,
            "guardian_phone": "",
        })

    def test_ui_routes_serve_only_the_expected_files(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"<title>Stech</title>", page.data)
        self.assertNotIn(b"fonts.googleapis.com", page.data)
        self.assertIn(b'<script src="app.js" defer></script>', page.data)
        self.assertIn(b'<link rel="manifest" href="/manifest.webmanifest">', page.data)
        with self.client.get("/app.js") as javascript:
            self.assertEqual(javascript.status_code, 200)
            self.assertNotIn(b"window.print", javascript.data)
        with self.client.get("/style.css") as stylesheet:
            self.assertEqual(stylesheet.status_code, 200)
            self.assertNotIn(b"@media print", stylesheet.data)
        manifest_response = self.client.get("/manifest.webmanifest")
        self.assertEqual(manifest_response.status_code, 200)
        manifest = manifest_response.get_json()
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual({icon["sizes"] for icon in manifest["icons"]}, {"192x192", "512x512"})
        with self.client.get("/sw.js") as worker:
            self.assertEqual(worker.status_code, 200)
        for size in (192, 512):
            with self.client.get(f"/app-icon-{size}.png") as icon:
                self.assertEqual(icon.status_code, 200)
                self.assertTrue(icon.data.startswith(b"\x89PNG"))
                self.assertEqual(int.from_bytes(icon.data[16:20], "big"), size)
                self.assertEqual(int.from_bytes(icon.data[20:24], "big"), size)
        with self.client.get("/logo.png") as logo:
            self.assertEqual(logo.status_code, 200)
            self.assertTrue(logo.data.startswith(b"\x89PNG"))
        self.assertEqual(self.client.get("/app.py").status_code, 404)
        self.assertEqual(self.client.get("/_.env").status_code, 404)
        self.assertEqual(page.headers["X-Frame-Options"], "DENY")

    def test_role_permissions_and_complete_attendance_flow(self):
        self.assertIsNone(self.call_api("/api/me").get_json()["user"])
        self.assertEqual(self.call_api("/api/classes").status_code, 401)

        self.assertEqual(self.login("admin", password="test-admin-password").status_code, 200)
        class_response = self.call_api("/api/classes", "POST", {"name": "Hifz 1"})
        self.assertEqual(class_response.status_code, 201)
        class_id = class_response.get_json()["id"]
        self.assertEqual(self.call_api("/api/classes", "POST", {"name": "hIFz 1"}).status_code, 409)

        teacher_response = self.call_api("/api/teachers", "POST", {
            "username": "teacher01", "name": "Teacher One", "phone": "", "password": "teacher-pass",
            "class_ids": [class_id],
        })
        self.assertEqual(teacher_response.status_code, 201)
        self.assertEqual(self.add_student(class_id, "S001", "Student One", 1).status_code, 201)
        self.assertEqual(self.add_student(class_id, "S002", "Student Two", 2).status_code, 201)
        self.assertEqual(self.add_student(class_id, "S003", "Student Three", 3).status_code, 201)
        students = self.call_api(f"/api/students?class_id={class_id}").get_json()
        student_ids = {row["admission_no"]: row["id"] for row in students}

        today_date = madrasa.app_today()
        today = today_date.isoformat()
        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("teacher", "TEACHER01", "teacher-pass").status_code, 200)
        self.assertEqual(self.call_api("/api/attendance").status_code, 400)
        invalid = self.call_api("/api/attendance", "POST", {
            "class_id": class_id, "date": today, "records": [None]
        })
        self.assertEqual(invalid.status_code, 400)

        saved = self.call_api("/api/attendance", "POST", {
            "class_id": class_id,
            "date": today,
            "records": [
                {"student_id": student_ids["S001"], "status": "present"},
                {"student_id": student_ids["S002"], "status": "late"},
            ],
        })
        self.assertEqual(saved.status_code, 200)
        same_day = self.call_api(f"/api/attendance?class_id={class_id}&date={today}").get_json()
        self.assertFalse(same_day["locked"])
        self.assertIsNone(same_day["locked_reason"])
        self.assertEqual(same_day["marked_by"], "Teacher One")
        self.assertEqual(
            {row["admission_no"]: row["status"] for row in same_day["students"]},
            {"S001": "present", "S002": "late", "S003": "absent"},
        )
        updated_same_day = self.call_api("/api/attendance", "POST", {
            "class_id": class_id, "date": today,
            "records": [
                {"student_id": student_ids["S001"], "status": "present"},
                {"student_id": student_ids["S002"], "status": "present"},
            ],
        })
        self.assertEqual(updated_same_day.status_code, 200)
        same_day = self.call_api(f"/api/attendance?class_id={class_id}&date={today}").get_json()
        self.assertFalse(same_day["locked"])
        self.assertEqual(
            {row["admission_no"]: row["status"] for row in same_day["students"]},
            {"S001": "present", "S002": "present", "S003": "absent"},
        )
        yesterday = (today_date - madrasa.timedelta(days=1)).isoformat()
        closed = self.call_api(f"/api/attendance?class_id={class_id}&date={yesterday}").get_json()
        self.assertTrue(closed["locked"])
        self.assertEqual(closed["locked_reason"], "day_closed")
        self.assertEqual(self.call_api("/api/attendance", "POST", {
            "class_id": class_id, "date": yesterday, "records": []
        }).status_code, 409)
        self.assertEqual(self.call_api("/api/stats").status_code, 403)

        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("student", "student one", "15082012").status_code, 200)
        own_report = self.call_api(
            f"/api/report?year={today_date.year}&month={today_date.month}"
            f"&student_id={student_ids['S002']}"
        )
        report_data = own_report.get_json()
        self.assertEqual(report_data["student"]["admission_no"], "S001")
        self.assertEqual(report_data["month_summary"]["total"], 1)
        self.assertEqual(report_data["days"][0]["status"], "present")
        self.assertEqual(self.call_api("/api/classes").status_code, 403)

        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("admin", password="test-admin-password").status_code, 200)
        stats = self.call_api("/api/stats?date=" + today)
        self.assertEqual(stats.status_code, 200)
        updated = self.call_api("/api/attendance", "POST", {
            "class_id": class_id,
            "date": today,
            "records": [{"student_id": student_ids["S001"], "status": "absent"}],
        })
        self.assertEqual(updated.status_code, 200)
        stats_data = self.call_api("/api/stats?date=" + today).get_json()
        self.assertEqual(
            (stats_data["students"], stats_data["teachers"], stats_data["classes"]),
            (3, 1, 1),
        )
        self.assertEqual(
            (stats_data["today"][0]["present"], stats_data["today"][0]["absent"]),
            (0, 3),
        )
        student_report = self.call_api(
            f"/api/report?year={today_date.year}&month={today_date.month}"
            f"&student_id={student_ids['S001']}"
        ).get_json()
        self.assertEqual(student_report["month_summary"]["absent"], 1)
        self.assertEqual(self.call_api("/api/students/999999", "PUT", {
            "admission_no": "S999", "name": "Missing", "dob": "2012-08-15",
            "class_id": class_id, "roll_no": 1, "guardian_phone": "",
        }).status_code, 404)

    def test_login_throttle_and_input_validation(self):
        for _ in range(5):
            self.assertEqual(self.login("teacher", "missing", "wrong").status_code, 401)
        self.assertEqual(self.login("teacher", "missing", "wrong").status_code, 429)
        self.assertEqual(self.login("unknown", password="wrong").status_code, 429)

        madrasa.FAILS.clear()
        self.assertEqual(self.login("unknown", password="wrong").status_code, 400)
        self.assertEqual(self.login("admin", password="wrong").status_code, 401)
        self.assertEqual(self.call_api("/api/classes", "POST", {"name": "No auth"}).status_code, 401)

    def test_vercel_requires_persistent_database_and_session_secret(self):
        with self.assertRaisesRegex(SystemExit, "DATABASE_URL"):
            madrasa.validate_runtime_environment(True, "", "stable-test-secret")
        with self.assertRaisesRegex(SystemExit, "SECRET_KEY"):
            madrasa.validate_runtime_environment(True, "postgresql://test", "")
        madrasa.validate_runtime_environment(True, "postgresql://test", "stable-test-secret")

    def test_vercel_uses_root_flask_entrypoint_without_path_rewrite(self):
        with open(os.path.join(madrasa.BASE_DIR, "vercel.json"), encoding="utf-8") as config_file:
            config = json.load(config_file)
        self.assertIn("app.py", config["functions"])
        self.assertNotIn("rewrites", config)

    def test_student_input_errors_are_client_errors(self):
        self.assertEqual(self.login("admin", password="test-admin-password").status_code, 200)
        invalid_student = self.call_api("/api/students", "POST", {
            "admission_no": "S001", "name": "Student", "dob": "2012-08-15",
            "class_id": "not-a-number", "roll_no": "", "guardian_phone": "",
        })
        self.assertEqual(invalid_student.status_code, 400)

    def test_student_name_dob_login_and_parent_details(self):
        self.assertEqual(self.login("admin", password="test-admin-password").status_code, 200)
        class_id = self.call_api("/api/classes", "POST", {"name": "Login Class"}).get_json()["id"]
        added = self.add_student(
            class_id, "LOGIN01", "Student Login", 1, "Father Login", "Mother Login", "Teacher",
        )
        self.assertEqual(added.status_code, 201)
        listed = self.call_api("/api/students").get_json()[0]
        self.assertEqual(listed["father_name"], "Father Login")
        self.assertEqual(listed["mother_name"], "Mother Login")
        self.assertEqual(listed["occupation"], "Teacher")

        updated = self.call_api("/api/students/" + str(listed["id"]), "PUT", {
            "admission_no": "LOGIN01", "name": "Student Login", "dob": "2012-08-15",
            "father_name": "Updated Father", "mother_name": "Mother Login", "occupation": "Doctor",
            "class_id": class_id, "roll_no": 1, "guardian_phone": "",
        })
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(self.call_api("/api/students").get_json()[0]["father_name"], "Updated Father")
        legacy_update = self.call_api("/api/students/" + str(listed["id"]), "PUT", {
            "admission_no": "LOGIN01", "name": "Student Login", "dob": "2012-08-15",
            "class_id": class_id, "roll_no": 1, "guardian_phone": "",
        })
        self.assertEqual(legacy_update.status_code, 200)
        preserved = self.call_api("/api/students").get_json()[0]
        self.assertEqual(
            (preserved["father_name"], preserved["mother_name"], preserved["occupation"]),
            ("Updated Father", "Mother Login", "Doctor"),
        )
        self.assertEqual(self.add_student(class_id, "LOGIN02", "student login", 2).status_code, 409)
        self.assertEqual(self.add_student(class_id, "LOGIN03", "Other Student", 3).status_code, 201)
        second_student = next(
            row for row in self.call_api("/api/students").get_json()
            if row["admission_no"] == "LOGIN03"
        )
        self.assertEqual(self.call_api("/api/students/" + str(second_student["id"]), "PUT", {
            "admission_no": "LOGIN03", "name": "Student Login", "dob": "2012-08-15",
            "class_id": class_id, "roll_no": 3, "guardian_phone": "",
        }).status_code, 409)

        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("student", "STUDENT LOGIN", "15082012").status_code, 200)
        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("student", "LOGIN01", "15082012").status_code, 401)

    def test_student_login_rejects_ambiguous_legacy_records(self):
        self.assertEqual(self.login("admin", password="test-admin-password").status_code, 200)
        class_id = self.call_api("/api/classes", "POST", {"name": "Legacy Class"}).get_json()["id"]
        self.assertEqual(self.add_student(class_id, "LEGACY01", "Legacy Student", 1).status_code, 201)
        with madrasa.app.app_context():
            madrasa.db().execute(
                "INSERT INTO students(admission_no,name,dob,class_id,roll_no,guardian_phone,pw_hash) "
                "VALUES(?,?,?,?,?,?,?)",
                ("LEGACY02", "Legacy Student", "2012-08-15", class_id, 2, "",
                 madrasa.generate_password_hash("15082012")),
            )
            madrasa.db().commit()
        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("student", "Legacy Student", "15082012").status_code, 401)

    def test_deleting_students_and_teachers_requires_admin_password(self):
        self.assertEqual(self.login("admin", password="test-admin-password").status_code, 200)
        class_id = self.call_api("/api/classes", "POST", {"name": "Delete Class"}).get_json()["id"]
        self.assertEqual(self.add_student(class_id, "DEL001", "Delete Student", 1).status_code, 201)
        self.assertEqual(self.call_api("/api/teachers", "POST", {
            "username": "delete-teacher", "name": "Delete Teacher", "phone": "",
            "password": "teacher-pass", "class_ids": [class_id],
        }).status_code, 201)
        student_id = self.call_api("/api/students").get_json()[0]["id"]
        teacher_id = self.call_api("/api/teachers").get_json()[0]["id"]

        for path in (f"/api/students/{student_id}", f"/api/teachers/{teacher_id}"):
            self.assertEqual(self.call_api(path, "DELETE", {}).status_code, 403)
            self.assertEqual(self.call_api(path, "DELETE", {"admin_password": "wrong-password"}).status_code, 403)
        self.assertEqual(self.call_api(f"/api/students/{student_id}", "DELETE", {
            "admin_password": "test-admin-password",
        }).status_code, 200)
        self.assertEqual(self.call_api(f"/api/teachers/{teacher_id}", "DELETE", {
            "admin_password": "test-admin-password",
        }).status_code, 200)
        self.assertEqual(self.call_api("/api/students").get_json(), [])
        self.assertEqual(self.call_api("/api/teachers").get_json(), [])

    def test_broadcast_messages_and_teacher_class_access(self):
        self.assertEqual(self.login("admin", password="test-admin-password").status_code, 200)
        first_class = self.call_api("/api/classes", "POST", {"name": "Class A"}).get_json()["id"]
        second_class = self.call_api("/api/classes", "POST", {"name": "Class B"}).get_json()["id"]
        self.assertEqual(self.call_api("/api/teachers", "POST", {
            "username": "teacher-a", "name": "Teacher A", "phone": "",
            "password": "teacher-pass", "class_ids": [first_class],
        }).status_code, 201)
        self.assertEqual(self.call_api("/api/teachers", "POST", {
            "username": "teacher-b", "name": "Teacher B", "phone": "",
            "password": "teacher-pass", "class_ids": [],
        }).status_code, 201)
        self.assertEqual(self.add_student(first_class, "A001", "Student A", 1).status_code, 201)
        self.assertEqual(self.add_student(second_class, "B001", "Student B", 1).status_code, 201)

        student_announcement = self.call_api("/api/messages", "POST", {
            "audience": "student", "body": "Announcement for every student",
        })
        teacher_announcement = self.call_api("/api/messages", "POST", {
            "audience": "teacher", "body": "Announcement for every teacher",
        })
        self.assertEqual(student_announcement.status_code, 201)
        self.assertEqual(teacher_announcement.status_code, 201)
        deleted = self.call_api("/api/messages", "POST", {
            "audience": "student", "body": "Remove this announcement",
        })
        self.assertEqual(deleted.status_code, 201)
        deleted_id = deleted.get_json()["id"]
        self.assertEqual(self.call_api(f"/api/messages/{deleted_id}", "DELETE").status_code, 200)
        self.assertEqual(self.call_api(f"/api/messages/{deleted_id}", "DELETE").status_code, 404)
        self.assertEqual(self.call_api("/api/messages/recipients").status_code, 404)
        self.assertEqual(self.call_api("/api/messages", "POST", {
            "recipient_role": "student", "recipient_id": 1, "body": "Private",
        }).status_code, 400)

        today = madrasa.app_today().isoformat()
        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("teacher", "teacher-a", "teacher-pass").status_code, 200)
        visible_classes = self.call_api("/api/classes").get_json()
        self.assertEqual([item["id"] for item in visible_classes], [first_class])
        self.assertEqual(self.call_api(
            f"/api/attendance?class_id={second_class}&date={today}"
        ).status_code, 403)
        self.assertEqual(self.call_api("/api/attendance", "POST", {
            "class_id": second_class, "date": today, "records": [],
        }).status_code, 403)
        teacher_messages = self.call_api("/api/messages").get_json()["items"]
        teacher_message_ids = {item["id"] for item in teacher_messages}
        self.assertIn(student_announcement.get_json()["id"], teacher_message_ids)
        self.assertIn(teacher_announcement.get_json()["id"], teacher_message_ids)
        teacher_post = self.call_api("/api/messages", "POST", {
            "audience": "student", "body": "Teacher announcement",
        })
        self.assertEqual(teacher_post.status_code, 201)
        self.assertEqual(self.call_api("/api/messages", "POST", {
            "audience": "teacher", "body": "Unauthorized audience",
        }).status_code, 403)
        self.assertEqual(self.call_api(
            f"/api/messages/{teacher_post.get_json()['id']}", "DELETE"
        ).status_code, 403)

        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("teacher", "teacher-b", "teacher-pass").status_code, 200)
        self.assertEqual(self.call_api("/api/classes").get_json(), [])
        self.assertIn(
            teacher_announcement.get_json()["id"],
            {item["id"] for item in self.call_api("/api/messages").get_json()["items"]},
        )

        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("student", "Student A", "15082012").status_code, 200)
        student_messages = self.call_api("/api/messages").get_json()["items"]
        student_message_ids = {item["id"] for item in student_messages}
        self.assertIn(student_announcement.get_json()["id"], student_message_ids)
        self.assertIn(teacher_post.get_json()["id"], student_message_ids)
        self.assertNotIn(teacher_announcement.get_json()["id"], student_message_ids)
        self.assertEqual(self.call_api("/api/messages", "POST", {
            "audience": "student", "body": "Students cannot post",
        }).status_code, 403)

    def test_admin_can_lock_today_as_leave_and_reports_exclude_leave_days(self):
        today = madrasa.app_today().isoformat()
        self.assertEqual(self.call_api("/api/attendance/lock", "POST", {
            "class_id": 1, "date": today, "status": "leave",
        }).status_code, 401)

        self.assertEqual(self.login("admin", password="test-admin-password").status_code, 200)
        class_id = self.call_api("/api/classes", "POST", {"name": "Leave class"}).get_json()["id"]
        self.assertEqual(self.add_student(class_id, "L001", "Leave Student", 1).status_code, 201)
        student_id = self.call_api("/api/students").get_json()[0]["id"]
        self.assertEqual(self.call_api("/api/teachers", "POST", {
            "username": "leave-teacher", "name": "Leave Teacher", "phone": "",
            "password": "teacher-pass", "class_ids": [class_id],
        }).status_code, 201)
        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("teacher", "leave-teacher", "teacher-pass").status_code, 200)
        self.assertEqual(self.call_api("/api/attendance", "POST", {
            "class_id": class_id, "date": today,
            "records": [{"student_id": student_id, "status": "present"}],
        }).status_code, 200)
        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("admin", password="test-admin-password").status_code, 200)

        invalid = self.call_api("/api/attendance/lock", "POST", {
            "class_id": class_id, "date": today, "status": "present",
        })
        self.assertEqual(invalid.status_code, 400)
        locked = self.call_api("/api/attendance/lock", "POST", {
            "class_id": class_id, "date": today, "status": "leave",
        })
        self.assertEqual(locked.status_code, 200)
        self.assertEqual(locked.get_json()["marked_leave"], 1)

        attendance = self.call_api(
            f"/api/attendance?class_id={class_id}&date={today}"
        ).get_json()
        self.assertTrue(attendance["locked"])
        self.assertEqual(attendance["marked_by"], "Admin (manual leave)")
        self.assertEqual(attendance["students"][0]["status"], "leave")
        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("teacher", "leave-teacher", "teacher-pass").status_code, 200)
        self.assertEqual(self.call_api("/api/attendance", "POST", {
            "class_id": class_id, "date": today,
            "records": [{"student_id": student_id, "status": "present"}],
        }).status_code, 409)
        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("admin", password="test-admin-password").status_code, 200)
        daily_stats = self.call_api("/api/stats?date=" + today).get_json()
        class_stats = next(row for row in daily_stats["today"] if row["name"] == "Leave class")
        self.assertEqual(class_stats["leave"], 1)
        self.assertEqual(class_stats["absent"], 0)

        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("student", "Leave Student", "15082012").status_code, 200)
        report = self.call_api(
            f"/api/report?year={madrasa.app_today().year}&month={madrasa.app_today().month}"
        ).get_json()
        self.assertEqual(report["days"][0]["status"], "leave")
        self.assertEqual(report["month_summary"]["leave"], 1)
        self.assertEqual(report["month_summary"]["total"], 1)
        self.assertEqual(report["month_summary"]["attendance_days"], 0)
        self.assertIsNone(report["month_summary"]["percent"])
        self.assertEqual(report["year_summary"]["leave"], 1)

    def test_sqlite_attendance_migration_preserves_existing_marks(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.executescript(
            "CREATE TABLE attendance_sessions(id INTEGER PRIMARY KEY);"
            "CREATE TABLE students(id INTEGER PRIMARY KEY);"
            "CREATE TABLE attendance("
            "session_id INTEGER NOT NULL REFERENCES attendance_sessions(id) ON DELETE CASCADE,"
            "student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,"
            "status TEXT NOT NULL CHECK(status IN ('present','absent','late')),"
            "PRIMARY KEY(session_id,student_id));"
            "CREATE INDEX idx_att_student ON attendance(student_id);"
            "INSERT INTO attendance_sessions(id) VALUES(1);"
            "INSERT INTO students(id) VALUES(1);"
            "INSERT INTO attendance(session_id,student_id,status) VALUES(1,1,'present');"
        )
        wrapped = madrasa.DatabaseConnection(connection, False)
        madrasa.migrate_attendance_status(wrapped)
        connection.commit()
        preserved = connection.execute(
            "SELECT status FROM attendance WHERE session_id=1 AND student_id=1"
        ).fetchone()
        self.assertEqual(preserved["status"], "present")
        connection.execute(
            "UPDATE attendance SET status='leave' WHERE session_id=1 AND student_id=1"
        )
        marks = connection.execute(
            "SELECT status FROM attendance ORDER BY status"
        ).fetchall()
        self.assertEqual([row["status"] for row in marks], ["leave"])
        connection.close()

    def test_sqlite_student_details_migration_preserves_existing_students(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.executescript(
            "CREATE TABLE students(id INTEGER PRIMARY KEY, name TEXT NOT NULL, dob TEXT NOT NULL);"
            "INSERT INTO students(id,name,dob) VALUES(1,'Existing Student','2012-08-15');"
        )
        wrapped = madrasa.DatabaseConnection(connection, False)
        madrasa.migrate_student_details(wrapped)
        madrasa.migrate_student_details(wrapped)
        student = connection.execute(
            "SELECT name,dob,father_name,mother_name,occupation FROM students WHERE id=1"
        ).fetchone()
        self.assertEqual(tuple(student), ("Existing Student", "2012-08-15", "", "", ""))
        connection.close()

    def test_broadcast_message_history_supports_500_users(self):
        self.assertEqual(self.login("admin", password="test-admin-password").status_code, 200)
        class_id = self.call_api("/api/classes", "POST", {"name": "Scale class"}).get_json()["id"]
        self.assertEqual(self.call_api("/api/teachers", "POST", {
            "username": "scale-teacher", "name": "Scale Teacher", "phone": "",
            "password": "teacher-pass", "class_ids": [class_id],
        }).status_code, 201)
        password_hash = madrasa.generate_password_hash("15082012")
        with madrasa.app.app_context():
            conn = madrasa.db()
            conn.executemany(
                "INSERT INTO students(admission_no,name,dob,class_id,roll_no,guardian_phone,pw_hash) "
                "VALUES(?,?,?,?,?,?,?)",
                [
                    (f"R{i:04d}", f"Roster Student {i}", "2012-08-15", class_id, i + 1, "", password_hash)
                    for i in range(500)
                ],
            )
            conn.execute(
                "UPDATE students SET father_name=? WHERE name=?",
                ("Guardian Search Sample", "Roster Student 499"),
            )
            conn.commit()
            student_ids = [
                row["id"] for row in conn.execute(
                    "SELECT id FROM students WHERE class_id=? ORDER BY id", (class_id,)
                ).fetchall()
            ]
            conn.executemany(
                "INSERT INTO messages(sender_role,sender_id,sender_name,recipient_role,recipient_id,recipient_name,body,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                [
                    ("admin", 0, "Administrator", "student", student_ids[i], f"Roster Student {i}",
                     f"Notice {i}", madrasa.datetime.now(madrasa.APP_TIMEZONE).isoformat(timespec="seconds"))
                    for i in range(55)
                ],
            )
            conn.commit()

        first_page = self.call_api("/api/messages").get_json()
        self.assertEqual(len(first_page["items"]), 50)
        self.assertTrue(first_page["has_more"])
        cursor = first_page["items"][-1]["id"]
        older_page = self.call_api(f"/api/messages?before={cursor}").get_json()
        self.assertEqual(len(older_page["items"]), 5)
        self.assertFalse(older_page["has_more"])
        self.assertFalse(
            {row["id"] for row in first_page["items"]}
            & {row["id"] for row in older_page["items"]}
        )
        self.assertEqual(self.call_api("/api/messages/recipients").status_code, 404)
        student_page = self.call_api("/api/students?limit=50&page=1").get_json()
        self.assertEqual((len(student_page["items"]), student_page["total"]), (50, 500))
        searched_page = self.call_api(
            "/api/students?limit=50&page=1&search=Roster%20Student%20499"
        ).get_json()
        self.assertEqual(searched_page["total"], 1)
        self.assertEqual(searched_page["items"][0]["name"], "Roster Student 499")
        guardian_search = self.call_api(
            "/api/students?limit=50&page=1&search=Guardian%20Search%20Sample"
        ).get_json()
        self.assertEqual(guardian_search["total"], 1)

        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("teacher", "scale-teacher", "teacher-pass").status_code, 200)
        self.assertEqual(self.call_api("/api/messages").get_json()["items"], [])
        announcement = self.call_api("/api/messages", "POST", {
            "audience": "student", "body": "Announcement for the whole school",
        })
        self.assertEqual(announcement.status_code, 201)
        self.assertEqual(self.call_api("/api/logout", "POST").status_code, 200)
        self.assertEqual(self.login("student", "Roster Student 0", "15082012").status_code, 200)
        visible_messages = self.call_api("/api/messages").get_json()["items"]
        self.assertIn(announcement.get_json()["id"], {item["id"] for item in visible_messages})


if __name__ == "__main__":
    unittest.main()
