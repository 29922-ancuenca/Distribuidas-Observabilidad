"""
Servicio de Identidad (Opción A - JWT propio)
Endpoints:
  POST /auth/login   -> emite JWT firmado (HS256) con claims sub, role, iat, exp, iss, aud
  GET  /auth/verify  -> valida el JWT recibido en Authorization: Bearer <token>
  GET  /health       -> healthcheck
  GET  /metrics      -> métricas Prometheus
"""
import os
import time
import datetime as dt

import jwt
from flask import Flask, jsonify, request, g, Response
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from werkzeug.security import generate_password_hash, check_password_hash

SERVICE_NAME = "identity-service"

JWT_SECRET = os.environ.get("JWT_SECRET")
if not JWT_SECRET or len(JWT_SECRET) < 32:
    raise RuntimeError("JWT_SECRET no definido o demasiado corto (mínimo 32 caracteres). Revise su .env")

JWT_ALGORITHM = "HS256"
JWT_ISSUER = os.environ.get("JWT_ISSUER", "fintech-identity")
JWT_AUDIENCE = os.environ.get("JWT_AUDIENCE", "fintech-transactions")
TOKEN_TTL_SECONDS = int(os.environ.get("TOKEN_TTL_SECONDS", "300"))

# Usuarios de demostración (contraseñas hasheadas en memoria; se leen del .env)
USERS = {
    os.environ.get("DEMO_ADMIN_USER", "admin"): {
        "password": generate_password_hash(os.environ.get("DEMO_ADMIN_PASSWORD", "admin123")),
        "role": "admin",
    },
    os.environ.get("DEMO_CLIENT_USER", "cliente"): {
        "password": generate_password_hash(os.environ.get("DEMO_CLIENT_PASSWORD", "cliente123")),
        "role": "cliente",
    },
}

app = Flask(__name__)

# ---------------- Métricas Prometheus ----------------
REQUESTS = Counter(
    "http_requests_total",
    "Total de peticiones HTTP",
    ["service", "method", "endpoint", "status"],
)
LATENCY = Histogram(
    "http_request_duration_seconds",
    "Latencia de peticiones HTTP en segundos",
    ["service", "endpoint"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 10),
)
LOGIN_FAILURES = Counter(
    "auth_login_failures_total",
    "Intentos de login fallidos (posible fuerza bruta)",
    ["service", "username"],
)


@app.before_request
def _start_timer():
    g.start = time.perf_counter()


@app.after_request
def _record_metrics(response):
    endpoint = request.url_rule.rule if request.url_rule else "unknown"
    if endpoint != "/metrics":
        elapsed = time.perf_counter() - g.get("start", time.perf_counter())
        REQUESTS.labels(SERVICE_NAME, request.method, endpoint, str(response.status_code)).inc()
        LATENCY.labels(SERVICE_NAME, endpoint).observe(elapsed)
    return response


# ---------------- Endpoints ----------------
@app.post("/auth/login")
def login():
    data = request.get_json(silent=True) or {}
    username = data.get("username", "")
    password = data.get("password", "")

    user = USERS.get(username)
    if not user or not check_password_hash(user["password"], password):
        LOGIN_FAILURES.labels(SERVICE_NAME, username if user else "desconocido").inc()
        app.logger.warning("Login fallido para usuario=%s ip=%s", username, request.remote_addr)
        return jsonify(error="invalid_credentials", message="Usuario o contraseña incorrectos"), 401

    now = dt.datetime.now(dt.timezone.utc)
    payload = {
        "sub": username,
        "role": user["role"],
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "iat": now,
        "exp": now + dt.timedelta(seconds=TOKEN_TTL_SECONDS),
    }
    token = jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)
    return jsonify(access_token=token, token_type="Bearer", expires_in=TOKEN_TTL_SECONDS, role=user["role"]), 200


@app.get("/auth/verify")
def verify():
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return jsonify(valid=False, error="missing_token"), 401
    token = auth.split(" ", 1)[1].strip()
    try:
        claims = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],
            audience=JWT_AUDIENCE,
            issuer=JWT_ISSUER,
            options={"require": ["exp", "iat", "sub", "role"]},
        )
    except jwt.ExpiredSignatureError:
        return jsonify(valid=False, error="token_expired"), 401
    except jwt.InvalidTokenError as exc:
        return jsonify(valid=False, error="invalid_token", detail=str(exc)), 401
    return jsonify(valid=True, claims=claims), 200


@app.get("/health")
def health():
    return jsonify(status="ok", service=SERVICE_NAME), 200


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
