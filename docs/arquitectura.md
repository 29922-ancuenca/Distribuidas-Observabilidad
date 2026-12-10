# Arquitectura

> Los diagramas están en Mermaid: GitHub los renderiza automáticamente. Para el informe PDF
> puede exportarlos desde https://mermaid.live (PNG/SVG) o redibujarlos en draw.io.

## 1. Vista general (AWS EC2 + Docker Compose)

```mermaid
flowchart LR
    U[Cliente / script de pruebas] -->|"1. POST /auth/login :5000"| ID
    U -->|"3. /api/pagos con Bearer JWT :5001"| TX
    SRE[Equipo SRE / SecOps] -->|":3000 (solo IP del SRE)"| GF

    subgraph AWS["AWS - VPC / Subnet pública"]
      subgraph SG["Security Group: 22 y 3000 solo IP propia; 5000-5001 API"]
        subgraph EC2["EC2 Ubuntu + Docker Compose (red interna 'fintech')"]
          ID[Identity Service<br/>Flask + PyJWT HS256<br/>/auth/login /auth/verify /metrics]
          TX[Transactions API<br/>Flask + validación JWT + RBAC<br/>/api/pagos /api/error /metrics]
          PR[(Prometheus<br/>scrape cada 5s<br/>127.0.0.1:9090)]
          GF[Grafana OSS<br/>Dashboard + Alerting]
        end
      end
    end

    ID -->|"2. JWT firmado (sub, role, exp, iss, aud)"| U
    PR -. "GET /metrics" .-> ID
    PR -. "GET /metrics" .-> TX
    GF -->|"PromQL"| PR
    GF -->|"Bot API HTTPS (sendMessage)"| TG[Telegram<br/>Grupo SRE-Fintech]
```

## 2. Flujo de autenticación JWT

```mermaid
sequenceDiagram
    autonumber
    participant C as Cliente
    participant I as Identity Service
    participant A as Transactions API
    C->>I: POST /auth/login {username, password}
    alt credenciales válidas
        I-->>C: 200 {access_token (HS256), expires_in: 300}
    else credenciales inválidas
        I-->>C: 401 invalid_credentials (+1 métrica 401, +1 auth_login_failures_total)
    end
    C->>A: POST /api/pagos  Authorization: Bearer <JWT>
    A->>A: Verifica firma HS256, exp, iss, aud, claims requeridos
    alt token ausente / alterado / expirado
        A-->>C: 401 invalid_token | token_expired
    else token válido pero rol no permitido
        A-->>C: 403 forbidden
    else token válido y rol permitido
        A-->>C: 200 pago APROBADO
    end
```

## 3. Flujo de alertas hacia Telegram

```mermaid
sequenceDiagram
    autonumber
    participant S as Servicios (/metrics)
    participant P as Prometheus
    participant G as Grafana Alerting
    participant N as Notification Policy
    participant T as Telegram Bot (grupo SRE)
    loop cada 5 s
        P->>S: scrape http_requests_total, http_request_duration_seconds
    end
    loop cada 10 s
        G->>P: increase(http_requests_total{status="500"}[1m])
        G->>P: increase(http_requests_total{status=~"401|403"}[1m])
    end
    G->>G: Umbral superado (mayor a 5 / mayor a 10) -> estado FIRING
    G->>N: alerta con labels severity=critical, service, tipo
    N->>T: Contact point "telegram-sre" + plantilla "fintech.telegram"
    Note over T: 🔥 [FIRING] Incidente, severidad, servicio, valor
    G->>G: Valor vuelve bajo el umbral -> estado Normal
    N->>T: ✅ [RESOLVED] Incidente recuperado
```

## 4. Reglas de alerta

| Regla | Consulta PromQL | Condición | Labels |
|---|---|---|---|
| Alerta 1 - Incidente Operativo (HTTP 500) | `sum by (service) (increase(http_requests_total{status="500"}[1m]))` | mayor a 5 | severity=critical, tipo=Disponibilidad |
| Alerta 2 - Incidente de Seguridad (401/403) | `sum by (service) (increase(http_requests_total{status=~"401\|403"}[1m]))` | mayor a 10 | severity=critical, tipo=Seguridad - Identidad |
| Alerta 3 - Latencia p95 (extra) | `histogram_quantile(0.95, sum by (le, service) (rate(http_request_duration_seconds_bucket[1m])))` | mayor a 2 s | severity=critical |

Evaluación: cada 10 s, pending period 0 s, *No data* = OK.
Política: `severity = critical` → contact point `telegram-sre` (group_wait 5 s, group_interval 30 s).
