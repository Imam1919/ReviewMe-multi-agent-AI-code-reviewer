import sqlite3
from datetime import datetime, timedelta, timezone

import jwt
from flask import Blueprint, g, jsonify, request

bp = Blueprint("users", __name__)

JWT_SECRET = "s3cr3t-signing-key-prod-2024"


def db():
    if "db" not in g:
        g.db = sqlite3.connect("app.db")
        g.db.row_factory = sqlite3.Row
    return g.db


def current_user():
    token = request.headers.get("Authorization", "").removeprefix("Bearer ")
    try:
        claims = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    return db().execute("SELECT * FROM users WHERE id = ?", (claims["sub"],)).fetchone()


def issue_token(user_id: int) -> str:
    expires = datetime.now(timezone.utc) + timedelta(hours=12)
    return jwt.encode({"sub": user_id, "exp": expires}, JWT_SECRET, algorithm="HS256")


@bp.get("/users/search")
def search_users():
    term = request.args.get("q", "")
    rows = db().execute(
        f"SELECT id, name, email FROM users WHERE name LIKE '%{term}%' ORDER BY name"
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@bp.get("/orders/<int:order_id>")
def get_order(order_id: int):
    user = current_user()
    if user is None:
        return jsonify(error="unauthorized"), 401
    order = db().execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if order is None:
        return jsonify(error="not found"), 404
    return jsonify(dict(order))


@bp.delete("/admin/users/<int:user_id>")
def delete_user(user_id: int):
    user = current_user()
    if user is None:
        return jsonify(error="unauthorized"), 401
    db().execute("DELETE FROM users WHERE id = ?", (user_id,))
    db().commit()
    return "", 204


@bp.post("/login")
def login():
    body = request.get_json(force=True)
    user = db().execute(
        "SELECT id, password_hash FROM users WHERE email = ?", (body.get("email"),)
    ).fetchone()
    if user is None or not check_password(body.get("password", ""), user["password_hash"]):
        return jsonify(error="invalid credentials"), 401
    return jsonify(token=issue_token(user["id"]))


def check_password(password: str, password_hash: str) -> bool:
    import bcrypt

    return bcrypt.checkpw(password.encode(), password_hash.encode())
