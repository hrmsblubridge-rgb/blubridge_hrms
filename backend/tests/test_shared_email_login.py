# Login with shared email across multiple accounts (iteration 114)
import os
import requests
import pytest

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
EMAIL = "testlogin.shared@testlogin.invalid"


def _login(u, p):
    return requests.post(f"{BASE_URL}/api/auth/login", json={"username": u, "password": p}, timeout=30)


@pytest.mark.parametrize("ident,pwd,expected", [
    (EMAIL, "Shared@111", "testlogin_one"),
    (EMAIL, "Shared@222", "testlogin_two"),
    (EMAIL.upper(), "Shared@222", "testlogin_two"),
    ("  " + EMAIL + " ", "Shared@111", "testlogin_one"),
    ("testlogin_one", "Shared@111", "testlogin_one"),
    ("testlogin_two", "Shared@222", "testlogin_two"),
    ("admin", "pass123", "admin"),
])
def test_login_success(ident, pwd, expected):
    r = _login(ident, pwd)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["user"]["username"] == expected
    assert "password_hash" not in d["user"]
    assert isinstance(d["token"], str) and d["token"]


@pytest.mark.parametrize("ident,pwd", [
    (EMAIL, "wrong"),
    ("testlogin_one", "Shared@222"),  # other account's password must not work by username
    ("testlogin_two", "Shared@111"),
    ("", "x"),
    ("nouser_xyz", "x"),
])
def test_login_invalid(ident, pwd):
    r = _login(ident, pwd)
    assert r.status_code == 401
    assert r.json()["detail"] == "Invalid credentials"


def test_regex_injection_safe():
    r = _login(".*", "Shared@111")
    assert r.status_code == 401
