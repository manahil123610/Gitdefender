"""Small Flask demo application used by the Gitdefender sample pull request."""
from flask import Flask, request

from db import admin_credentials, find_user
from tokens import make_reset_token

app = Flask(__name__)


@app.route("/search")
def search():
    name = request.args.get("name", "")
    return {"users": [list(row) for row in find_user(name)]}


@app.route("/admin/defaults")
def admin_defaults():
    return admin_credentials()


@app.route("/reset-token/<username>")
def reset_token(username):
    return {"username": username, "token": make_reset_token()}


@app.route("/health")
def health():
    return {"status": "ok"}
