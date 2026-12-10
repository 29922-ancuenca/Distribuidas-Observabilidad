"""
API de Transacciones (protegida con JWT emitido por el Servicio de Identidad)
Endpoints:
  POST /api/pagos            -> roles: cliente, admin   (200)
  GET  /api/pagos            -> roles: cliente, admin   (200)
  GET  /api/admin/reportes   -> rol: admin              (403 si es cliente)
  GET  /api/error            -> requiere token, simula fallo interno (500)
  GET  /api/lento            -> requiere token, simula latencia (para probar p95)
  GET  /health, /metrics
Códigos: 401 = sin token / token inválido / expirado ; 403 = token válido pero rol no autorizado
"""
import os
import random
import time
import uuid
from functools import wraps

import jwt
from flask import Flask, jsonify, request, g, Response
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

SERVICE_NAME = "transactions-api"

JWT_SECRET = os.environ.get("JWT_SECRET")
if not JWT_SECRET or len(JWT_SECRET) < 32:
    raise RuntimeError("JWT_SECRET no definido o demasiado corto (mínimo 32 caracteres). Revise su .env")

JWT_ALGORITHM = "HS256"
JWT_ISSUER = os.environ.get("JWT_ISSUER", "fintech-identity")
JWT_AUDIENCE = os.environ.get("JWT_AUDIENCE", "fintech-transactions")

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
PAYMENTS = Counter("payments_processed_total", "Pagos procesados", ["service"])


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


# ---------------- Seguridad JWT ----------------
def require_token(roles=None):
    """Valida firma, expiración, issuer y audience del JWT. Si roles se indica, aplica RBAC (403)."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            auth = request.headers.get("Authorization", "")
            if not auth.startswith("Bearer "):
                return jsonify(error="missing_token", message="Se requiere Authorization: Bearer <token>"), 401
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
                return jsonify(error="token_expired", message="El token ha expirado"), 401
            except jwt.InvalidTokenError:
                return jsonify(error="invalid_token", message="Token inválido o manipulado"), 401

            if roles and claims.get("role") not in roles:
                return jsonify(error="forbidden", message=f"Rol '{claims.get('role')}' no autorizado"), 403

            g.user = claims
            return fn(*args, **kwargs)

        return wrapper

    return decorator


# ---------------- Endpoints de negocio ----------------
@app.post("/api/pagos")
@require_token(roles=["cliente", "admin"])
def crear_pago():
    data = request.get_json(silent=True) or {}
    monto = data.get("monto", 10.0)
    destino = data.get("destino", "cuenta-demo")
    time.sleep(random.uniform(0.01, 0.08))  # latencia realista
    PAYMENTS.labels(SERVICE_NAME).inc()
    return jsonify(
        id=str(uuid.uuid4()),
        estado="APROBADO",
        monto=monto,
        destino=destino,
        usuario=g.user["sub"],
    ), 200


@app.get("/api/pagos")
@require_token(roles=["cliente", "admin"])
def listar_pagos():
    return jsonify(usuario=g.user["sub"], pagos=[{"id": "demo-1", "monto": 25.5, "estado": "APROBADO"}]), 200


@app.get("/api/admin/reportes")
@require_token(roles=["admin"])
def reportes_admin():
    return jsonify(reporte="Resumen diario", total_pagos=PAYMENTS.labels(SERVICE_NAME)._value.get()), 200


@app.get("/api/error")
@require_token()
def simular_error():
    app.logger.error("Fallo interno simulado solicitado por %s", g.user["sub"])
    return jsonify(error="internal_error", message="Fallo simulado del procesador de pagos"), 500


@app.get("/api/lento")
@require_token()
def simular_lento():
    segundos = min(float(request.args.get("s", 2.5)), 10.0)
    time.sleep(segundos)
    return jsonify(message=f"Respuesta tras {segundos}s"), 200


@app.get("/health")
def health():
    return jsonify(status="ok", service=SERVICE_NAME), 200


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001)
