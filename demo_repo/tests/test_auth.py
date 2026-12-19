import sqlite3

from app.auth import find_user, login


def make_conn():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO users (name) VALUES ('alice')")
    return conn


def test_find_user():
    assert find_user(make_conn(), "alice")[1] == "alice"


def test_login_unknown_user():
    assert login(make_conn(), "bob", "wrong") is False
