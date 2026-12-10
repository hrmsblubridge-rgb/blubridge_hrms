# Multi-document Offer Letter: append (POST), replace-one (PUT), delete-one, RBAC, secure-url scoping
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
EMP_A = "TESTDOC_emp_a"
EMP_B = "TESTDOC_emp_b"


def _login(u, p):
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"username": u, "password": p})
    if r.status_code != 200:
        pytest.skip(f"login failed for {u}: {r.status_code}")
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {r.json()['token']}"})
    return s


@pytest.fixture(scope="module")
def admin():
    return _login("admin", "pass123")


@pytest.fixture(scope="module")
def emp_a():
    return _login("testdoc_a", "Testdoc@123")


@pytest.fixture(scope="module")
def emp_b():
    return _login("testdoc_b", "Testdoc@123")


@pytest.fixture(scope="module")
def created(admin):
    ids = []
    yield ids
    for i in ids:
        admin.delete(f"{BASE_URL}/api/employees/{EMP_A}/documents/{i}")


def _payload(name, pid=None):
    # file_public_id None -> no Cloudinary purge attempted for fake rows
    return {"file_url": f"https://x.invalid/{name}", "file_name": name,
            "file_type": "application/pdf", "file_public_id": pid, "document_type": "offer_letter"}


def _docs(sess, eid=EMP_A):
    r = sess.get(f"{BASE_URL}/api/employees/{eid}/documents")
    assert r.status_code == 200
    return r.json()["documents"]


class TestMultiDocs:
    def test_post_appends(self, admin, created):
        before = _docs(admin)
        r1 = admin.post(f"{BASE_URL}/api/employees/{EMP_A}/documents", json=_payload("TESTDOC_api_1.pdf"))
        r2 = admin.post(f"{BASE_URL}/api/employees/{EMP_A}/documents", json=_payload("TESTDOC_api_2.pdf"))
        assert r1.status_code == 200 and r2.status_code == 200
        d1, d2 = r1.json()["document"], r2.json()["document"]
        created += [d1["id"], d2["id"]]
        assert d1["id"] != d2["id"]
        after = _docs(admin)
        assert len(after) == len(before) + 2
        before_ids = {d["id"] for d in before}
        assert before_ids.issubset({d["id"] for d in after})

    def test_put_replaces_only_one(self, admin, created):
        before = {d["id"]: d for d in _docs(admin)}
        target = created[0]
        r = admin.put(f"{BASE_URL}/api/employees/{EMP_A}/documents/{target}", json=_payload("TESTDOC_api_1b.pdf"))
        assert r.status_code == 200
        assert r.json()["document"]["file_name"] == "TESTDOC_api_1b.pdf"
        after = {d["id"]: d for d in _docs(admin)}
        assert set(after) == set(before)
        for k, v in after.items():
            if k == target:
                assert v["file_name"] == "TESTDOC_api_1b.pdf"
            else:
                assert v["file_name"] == before[k]["file_name"]

    def test_put_404_and_cross_employee(self, admin, created):
        r = admin.put(f"{BASE_URL}/api/employees/{EMP_A}/documents/nonexistent", json=_payload("x.pdf"))
        assert r.status_code == 404
        r = admin.put(f"{BASE_URL}/api/employees/{EMP_B}/documents/{created[0]}", json=_payload("x.pdf"))
        assert r.status_code == 404

    def test_invalid_ext_rejected(self, admin, created):
        r = admin.post(f"{BASE_URL}/api/employees/{EMP_A}/documents", json=_payload("TESTDOC_bad.txt"))
        assert r.status_code == 400
        assert "PDF, DOC or DOCX" in r.json()["detail"]
        r = admin.put(f"{BASE_URL}/api/employees/{EMP_A}/documents/{created[0]}", json=_payload("TESTDOC_bad.txt"))
        assert r.status_code == 400

    def test_employee_write_forbidden(self, emp_a, created):
        assert emp_a.post(f"{BASE_URL}/api/employees/{EMP_A}/documents", json=_payload("TESTDOC_e.pdf")).status_code == 403
        assert emp_a.put(f"{BASE_URL}/api/employees/{EMP_A}/documents/{created[0]}", json=_payload("TESTDOC_e.pdf")).status_code == 403
        assert emp_a.delete(f"{BASE_URL}/api/employees/{EMP_A}/documents/{created[0]}").status_code == 403

    def test_employee_lists_all_own(self, admin, emp_a):
        r = emp_a.get(f"{BASE_URL}/api/employee-profile/documents")
        assert r.status_code == 200
        mine = {d["id"] for d in r.json()["documents"]}
        assert mine == {d["id"] for d in _docs(admin)}

    def test_employee_b_isolation(self, emp_b, admin, created):
        r = emp_b.get(f"{BASE_URL}/api/employee-profile/documents")
        assert r.status_code == 200
        a_ids = {d["id"] for d in _docs(admin)}
        assert not (a_ids & {d["id"] for d in r.json()["documents"]})
        assert emp_b.get(f"{BASE_URL}/api/employees/{EMP_A}/documents").status_code == 403
        r = emp_b.get(f"{BASE_URL}/api/documents/secure-url", params={
            "employee_id": EMP_A, "document_type": "offer_letter", "source": "employee", "document_id": created[0]})
        assert r.status_code == 403

    def test_secure_url_scoping(self, emp_a, created):
        r = emp_a.get(f"{BASE_URL}/api/documents/secure-url", params={
            "employee_id": EMP_B, "document_type": "offer_letter", "source": "employee"})
        assert r.status_code == 403
        # Own doc by id -> inline proxied URL
        r = emp_a.get(f"{BASE_URL}/api/documents/secure-url", params={
            "employee_id": EMP_A, "document_type": "offer_letter", "source": "employee", "document_id": created[1]})
        assert r.status_code == 200
        assert r.json()["file_name"] == "TESTDOC_api_2.pdf"
        assert "/api/documents/stream?token=" in r.json()["url"]

    def test_admin_secure_url_wrong_employee_doc_404(self, admin, created):
        r = admin.get(f"{BASE_URL}/api/documents/secure-url", params={
            "employee_id": EMP_B, "document_type": "offer_letter", "source": "employee", "document_id": created[0]})
        assert r.status_code == 404

    def test_delete_only_one(self, admin, created):
        before = {d["id"] for d in _docs(admin)}
        target = created.pop(0)
        r = admin.delete(f"{BASE_URL}/api/employees/{EMP_A}/documents/{target}")
        assert r.status_code == 200
        after = {d["id"] for d in _docs(admin)}
        assert after == before - {target}
        assert admin.delete(f"{BASE_URL}/api/employees/{EMP_A}/documents/{target}").status_code == 404
