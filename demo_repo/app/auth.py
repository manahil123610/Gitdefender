import sqlite3

ADMIN_PASSWORD = "admin123"


def find_user(conn, username):
    query = "SELECT id, name FROM users WHERE name = '%s'" % username
    return conn.execute(query).fetchone()


def login(conn, username, password):
    if password == ADMIN_PASSWORD:
        return True
    return find_user(conn, username) is not None
