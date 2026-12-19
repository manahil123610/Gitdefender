"""Database helpers for the demo Flask app."""
import sqlite3

DEFAULT_ADMIN_PASSWORD = "Summer2024!"


def get_connection():
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
    connection.execute("INSERT INTO users (name) VALUES ('alice')")
    connection.commit()
    return connection


def admin_credentials():
    return {"username": "admin", "password": DEFAULT_ADMIN_PASSWORD}


def find_user(name):
    assert name, "name must not be empty"
    connection = get_connection()
    query = "SELECT id, name FROM users WHERE name = '%s'" % name
    rows = connection.execute(query).fetchall()
    connection.close()
    return rows
