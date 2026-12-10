# Fintech: Identidad JWT + Observabilidad + Alertas a Telegram (AWS)

Sistema distribuido con dos microservicios desplegados en **AWS EC2** con **Docker Compose**:

| Servicio | Puerto | Descripción |
|---|---|---|
| `identity-service` | 5000 | Autentica usuarios y emite **JWT HS256** con `sub`, `role`, `iat`, `exp`, `iss`, `aud` |
| `transactions-api` | 5001 | API de pagos protegida con `Authorization: Bearer <token>` y control de roles |
| `prometheus` | 9090 (solo localhost) | Recolecta `/metrics` de ambos servicios cada 5 s |
| `grafana` | 3000 | Dashboard y alertas automáticas enviadas a un **bot de Telegram** |

Diagramas de arquitectura, flujo JWT y flujo de alertas: [docs/arquitectura.md](docs/arquitectura.md)

---

## 1. Endpoints y códigos HTTP

### Identity Service (`:5000`)
| Método | Ruta | Respuestas |
|---|---|---|
| POST | `/auth/login` body `{"username","password"}` | **200** `{access_token, expires_in}` · **401** credenciales inválidas |
| GET | `/auth/verify` (Bearer) | **200** claims · **401** token ausente, alterado o expirado |
| GET | `/metrics`, `/health` | Métricas Prometheus / healthcheck |

### Transactions API (`:5001`)
| Método | Ruta | Rol requerido | Respuestas |
|---|---|---|---|
| POST/GET | `/api/pagos` | `cliente`, `admin` | 200 · 401 · 403 |
| GET | `/api/admin/reportes` | `admin` | 200 · 401 · **403 si es cliente** |
| GET | `/api/error` | cualquier token válido | **500** (fallo simulado) |
| GET | `/api/lento?s=3` | cualquier token válido | 200 lento (prueba de latencia p95) |
| GET | `/metrics`, `/health` | público | |

- **401 Unauthorized**: no hay token, la firma no coincide (token manipulado), el token expiró o tiene un `iss`/`aud` incorrecto.
- **403 Forbidden**: el token es válido, pero el rol no tiene permiso.

### Métricas expuestas
- `http_requests_total{service, method, endpoint, status}`: contador por código (200/401/403/500).
- `http_request_duration_seconds_bucket{service, endpoint}`: histograma de latencia.
- `auth_login_failures_total{username}`: logins fallidos.
- `payments_processed_total`: pagos procesados.

---

## 2. Estructura del repositorio

```
├── identity-service/        app.py, Dockerfile, requirements.txt
├── transactions-api/        app.py, Dockerfile, requirements.txt
├── prometheus/prometheus.yml
├── grafana/
│   ├── dashboards/fintech.json              Dashboard (9 paneles)
│   └── provisioning/
│       ├── datasources/prometheus.yml       Data source Prometheus
│       ├── dashboards/dashboards.yml
│       └── alerting/                        Contact point, plantilla, política y reglas
├── scripts/simular_incidentes.sh            Simulación automatizada de los 3 escenarios
├── docs/arquitectura.md                     Diagramas
├── docker-compose.yml
├── .env.example                             Plantilla de variables (sin secretos)
└── .gitignore                               Excluye .env, *.pem y credenciales
```

---

## 3. Crear el bot de Telegram

1. En Telegram, abra **@BotFather**, envíe `/newbot`, elija nombre y usuario, y copie el **Bot API Token**.
2. Cree un grupo (por ejemplo, *SRE-Fintech*), añada el bot y escriba en el grupo `/start@NombreDeSuBot`.
3. Abra en el navegador `https://api.telegram.org/bot<TOKEN>/getUpdates` y copie el valor de `"chat":{"id": ...}`. En los grupos es negativo, por ejemplo `-1001234567890`.

---

## 4. Despliegue en AWS EC2

### 4.1 Crear la instancia
- AMI: **Ubuntu Server 22.04/24.04 LTS**. Tipo: **t3.small** (2 GB RAM) o superior.
- Key pair: descargue el `.pem`. **No lo suba al repositorio.**
- **Security Group** (principio de mínimo privilegio):

| Tipo | Puerto | Origen | Motivo |
|---|---|---|---|
| SSH | 22 | **Mi IP** (`x.x.x.x/32`) | Administración |
| Custom TCP | 3000 | **Mi IP** | Grafana (solo el equipo SRE) |
| Custom TCP | 5000 | Mi IP / 0.0.0.0/0 | Servicio de identidad (API pública) |
| Custom TCP | 5001 | Mi IP / 0.0.0.0/0 | API de transacciones (API pública) |

Prometheus (9090) **no se abre**. Solo escucha en `127.0.0.1` y Grafana lo consulta por la red interna de Docker. Si necesita verlo, use un túnel SSH: `ssh -i key.pem -L 9090:localhost:9090 ubuntu@<IP>`.

### 4.2 Instalar Docker en la EC2
```bash
ssh -i mi-llave.pem ubuntu@<IP_PUBLICA>
sudo apt update && sudo apt install -y git curl
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu && newgrp docker
docker compose version
```

### 4.3 Clonar, configurar y levantar
```bash
git clone https://github.com/<usuario>/<repo>.git && cd <repo>
cp .env.example .env
openssl rand -hex 32          # copie el resultado en JWT_SECRET
nano .env                     # JWT_SECRET, contraseñas, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
docker compose up -d --build
docker compose ps
```

### 4.4 Verificar
```bash
curl http://localhost:5000/health
curl http://localhost:5001/health
curl -s http://localhost:9090/api/v1/targets | grep -o '"health":"[a-z]*"'   # debe mostrar "up"
```
Grafana: `http://<IP_PUBLICA>:3000`, con el usuario y la contraseña de `GRAFANA_ADMIN_*`.
- **Dashboards → Fintech → "Fintech - Identidad y Transacciones"**: tasa de peticiones, errores 401/403, errores 500, latencia p95, logins fallidos y estado de los servicios.
- **Alerting → Contact points → telegram-sre → Test**: debe llegar un mensaje de prueba al grupo.

> Todo (data source, dashboard, contact point, plantilla, política y reglas) se crea automáticamente por *provisioning*
> a partir de las variables del `.env`. Si prefiere configurarlo manualmente desde la interfaz, elimine la carpeta
> `grafana/provisioning/alerting` y siga la sección 5.

---

## 5. Configuración de alertas en Grafana (referencia o configuración manual)

1. **Alerting → Contact points → + Add contact point**: Integration **Telegram**, con el Bot API Token y el Chat ID. Deje sin marcar *Disable resolved message*. Pulse **Test**.
2. **Notification templates**: cree `fintech.telegram` con el contenido de `grafana/provisioning/alerting/02-templates.yml`, y en el contact point ponga en *Message* `{{ template "fintech.telegram" . }}`. Parse mode: HTML.
3. **Notification policies**: cree una política hija con el matcher `severity = critical` que envíe a `telegram-sre`.
4. **Alert rules** (carpeta *Fintech*, grupo evaluado cada 10 s):
   - **Alerta 1 - Incidente Operativo (HTTP 500)**: `sum by (service) (increase(http_requests_total{status="500"}[1m]))` **IS ABOVE 5**.
   - **Alerta 2 - Incidente de Seguridad (401/403)**: `sum by (service) (increase(http_requests_total{status=~"401|403"}[1m]))` **IS ABOVE 10**.
   - Labels: `severity=critical`, `tipo=...`. Annotations: `summary`, `umbral`.

El mensaje enviado a Telegram incluye el **estado** (FIRING o RESOLVED), el **nombre del incidente**, el **tipo**, la **severidad**, el **servicio afectado**, el **valor métrico alcanzado**, el umbral y la **hora** de inicio y fin.

---

## 6. Simulación de incidentes

Desde la EC2 o desde su PC (Linux, macOS o Git Bash en Windows):
```bash
chmod +x scripts/simular_incidentes.sh
HOST=<IP_PUBLICA> ./scripts/simular_incidentes.sh todo   # los 3 escenarios
# o por separado:
HOST=<IP_PUBLICA> ./scripts/simular_incidentes.sh normal
HOST=<IP_PUBLICA> ./scripts/simular_incidentes.sh seguridad
HOST=<IP_PUBLICA> ./scripts/simular_incidentes.sh operativo
HOST=<IP_PUBLICA> ./scripts/simular_incidentes.sh latencia  # extra: p95 mayor a 2 s
```
Si cambió las contraseñas de demo, añada `CLIENT_USER=... CLIENT_PASS=...`.

| Escenario | Qué hace | Resultado esperado |
|---|---|---|
| 1. Flujo normal | Login → JWT → `/auth/verify` → 5 pagos 200 → cliente en `/api/admin/reportes` (403) → sin token (401) | Paneles de tráfico 200 |
| 2. Seguridad | 15 logins con contraseña errónea (401 en identity) y 15 peticiones con JWT alterado, payload cambiado a `role: admin` sin re-firmar (401 en la API) | 🔥 FIRING **Alerta 2** por servicio y, al minuto, ✅ RESOLVED |
| 3. Operativo | 20 llamadas a `/api/error` (500), luego tráfico sano | 🔥 FIRING **Alerta 1** y, tras ~1-2 min, ✅ RESOLVED |

Cada línea del script lleva su hora, para cruzarla con las capturas de Telegram.

---

## 7. Seguridad del repositorio
- Los secretos (`JWT_SECRET`, contraseñas, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`) **solo** viven en `.env`, que está en `.gitignore`.
- `.env.example` contiene únicamente marcadores `REEMPLAZAR`.
- No se usan credenciales de AWS en el código. El despliegue se hace por SSH con un key pair que no se versiona.
- Los contenedores de la aplicación se ejecutan con un usuario no root.
- Antes de cada push: `git status` y comprobar que `.env` **no** aparece.

## 8. Comandos útiles
```bash
docker compose logs -f transactions identity   # logs de los servicios
docker compose restart grafana                 # recargar provisioning
docker compose down                            # detener (añada -v para borrar datos)
```
