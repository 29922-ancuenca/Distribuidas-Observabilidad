#!/usr/bin/env bash
# =====================================================================
#  Simulación de incidentes - Fintech (JWT + Prometheus + Grafana + Telegram)
#
#  Uso:
#    ./scripts/simular_incidentes.sh [todo|normal|seguridad|operativo|latencia]
#
#  Variables (opcionales):
#    HOST=<ip-publica-ec2>   (por defecto: localhost)
#    ID_URL / API_URL        (por defecto: http://$HOST:5000 y http://$HOST:5001)
#    CLIENT_USER / CLIENT_PASS (credenciales de demo; por defecto cliente/cliente123)
#    WAIT_FIRING=90  WAIT_RESOLVED=150  (segundos de espera para observar alertas)
# =====================================================================
set -uo pipefail

HOST="${HOST:-localhost}"
ID_URL="${ID_URL:-http://$HOST:5000}"
API_URL="${API_URL:-http://$HOST:5001}"
CLIENT_USER="${CLIENT_USER:-cliente}"
CLIENT_PASS="${CLIENT_PASS:-cliente123}"
WAIT_FIRING="${WAIT_FIRING:-90}"
WAIT_RESOLVED="${WAIT_RESOLVED:-150}"
ESCENARIO="${1:-todo}"

VERDE='\033[0;32m'; ROJO='\033[0;31m'; AMARILLO='\033[1;33m'; AZUL='\033[0;34m'; NC='\033[0m'

ts()     { date '+%Y-%m-%d %H:%M:%S'; }
titulo() { echo -e "\n${AZUL}==================================================================${NC}"; echo -e "${AZUL}[$(ts)] $1${NC}"; echo -e "${AZUL}==================================================================${NC}"; }
info()   { echo -e "[$(ts)] $1"; }
esperar() {
  local seg=$1 msg=$2
  info "${AMARILLO}${msg} (esperando ${seg}s)...${NC}"
  for ((i=seg; i>0; i--)); do printf "\r   quedan %3ds " "$i"; sleep 1; done; printf "\r%20s\r" " "
}
# Devuelve solo el código HTTP
http_code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }

obtener_token() {
  local resp
  resp=$(curl -s -X POST "$ID_URL/auth/login" -H 'Content-Type: application/json' \
         -d "{\"username\":\"$1\",\"password\":\"$2\"}")
  echo "$resp" | sed -nE 's/.*"access_token" *: *"([^"]+)".*/\1/p'
}

# ---------------------------------------------------------------------
escenario_normal() {
  titulo "ESCENARIO 1: FLUJO NORMAL (login -> JWT -> API protegida 200 OK)"
  info "POST $ID_URL/auth/login  (usuario: $CLIENT_USER)"
  TOKEN=$(obtener_token "$CLIENT_USER" "$CLIENT_PASS")
  if [[ -z "$TOKEN" ]]; then
    echo -e "${ROJO}No se pudo obtener el token. ¿Están arriba los servicios en $ID_URL?${NC}"; exit 1
  fi
  info "${VERDE}JWT obtenido:${NC} ${TOKEN:0:40}..."

  info "GET  $ID_URL/auth/verify"
  curl -s "$ID_URL/auth/verify" -H "Authorization: Bearer $TOKEN"; echo

  for i in 1 2 3 4 5; do
    code=$(http_code -X POST "$API_URL/api/pagos" -H "Authorization: Bearer $TOKEN" \
           -H 'Content-Type: application/json' -d "{\"monto\": $((i*10)), \"destino\": \"cuenta-00$i\"}")
    info "POST /api/pagos #$i  -> ${VERDE}$code${NC}"
  done
  info "Ejemplo de respuesta:"
  curl -s -X POST "$API_URL/api/pagos" -H "Authorization: Bearer $TOKEN" \
       -H 'Content-Type: application/json' -d '{"monto": 99.9, "destino": "cuenta-demo"}'; echo

  info "Control de roles: cliente intenta GET /api/admin/reportes -> $(http_code "$API_URL/api/admin/reportes" -H "Authorization: Bearer $TOKEN") (esperado 403)"
  info "Sin token: GET /api/pagos -> $(http_code "$API_URL/api/pagos") (esperado 401)"
}

# ---------------------------------------------------------------------
escenario_seguridad() {
  titulo "ESCENARIO 2: INCIDENTE DE SEGURIDAD (fuerza bruta + JWT alterado)"
  info "2.a) 15 intentos de login con contraseña incorrecta contra el Servicio de Identidad"
  for i in $(seq 1 15); do
    code=$(http_code -X POST "$ID_URL/auth/login" -H 'Content-Type: application/json' \
           -d "{\"username\":\"admin\",\"password\":\"clave-falsa-$i\"}")
    info "  login fallido #$i -> ${ROJO}$code${NC}"
  done

  info "2.b) 15 peticiones a la API con un JWT alterado (firma manipulada)"
  local valido alterado
  valido=$(obtener_token "$CLIENT_USER" "$CLIENT_PASS")
  # Se cambia el payload (rol cliente -> admin) sin re-firmar: la firma ya no coincide
  local header payload firma
  IFS='.' read -r header payload firma <<< "$valido"
  payload_falso=$(echo -n '{"sub":"atacante","role":"admin","iss":"fintech-identity","aud":"fintech-transactions","iat":1700000000,"exp":4102444800}' \
                  | base64 | tr -d '=\n' | tr '/+' '_-')
  alterado="$header.$payload_falso.$firma"
  for i in $(seq 1 15); do
    code=$(http_code -X POST "$API_URL/api/pagos" -H "Authorization: Bearer $alterado" \
           -H 'Content-Type: application/json' -d '{"monto": 100000}')
    info "  JWT alterado #$i -> ${ROJO}$code${NC}"
  done

  info "Respuesta de la API ante el token manipulado:"
  curl -s "$API_URL/api/pagos" -H "Authorization: Bearer $alterado"; echo

  esperar "$WAIT_FIRING" "Revise Telegram: debe llegar 🔥 FIRING de 'Alerta 2 - Incidente de Seguridad'"
  info "${VERDE}Tras ~1-2 min sin ataques llegará ✅ RESOLVED de la Alerta 2.${NC}"
}

# ---------------------------------------------------------------------
escenario_operativo() {
  titulo "ESCENARIO 3: INCIDENTE OPERATIVO (ráfaga de HTTP 500 en /api/error)"
  local token
  token=$(obtener_token "$CLIENT_USER" "$CLIENT_PASS")
  for i in $(seq 1 20); do
    code=$(http_code "$API_URL/api/error" -H "Authorization: Bearer $token")
    info "  GET /api/error #$i -> ${ROJO}$code${NC}"
    sleep 0.5
  done

  esperar "$WAIT_FIRING" "Revise Telegram: debe llegar 🔥 FIRING de 'Alerta 1 - Incidente Operativo (HTTP 500)'"

  titulo "RECUPERACIÓN: se detienen los fallos y el servicio vuelve a operar con normalidad"
  for i in $(seq 1 10); do
    code=$(http_code -X POST "$API_URL/api/pagos" -H "Authorization: Bearer $token" \
           -H 'Content-Type: application/json' -d '{"monto": 5}')
    info "  POST /api/pagos (tráfico sano) #$i -> ${VERDE}$code${NC}"
    sleep 1
  done
  esperar "$WAIT_RESOLVED" "Revise Telegram: debe llegar ✅ RESOLVED de la Alerta 1"
}

# ---------------------------------------------------------------------
escenario_latencia() {
  titulo "ESCENARIO EXTRA: LATENCIA ALTA (p95 mayor a 2s) en /api/lento"
  local token
  token=$(obtener_token "$CLIENT_USER" "$CLIENT_PASS")
  for i in $(seq 1 8); do
    code=$(http_code "$API_URL/api/lento?s=3" -H "Authorization: Bearer $token")
    info "  GET /api/lento?s=3 #$i -> $code"
  done
  esperar "$WAIT_FIRING" "Revise Telegram: debe llegar 🔥 FIRING de 'Alerta 3 - Latencia p95 elevada'"
}

info "Servicio de Identidad: $ID_URL"
info "API de Transacciones: $API_URL"

case "$ESCENARIO" in
  normal)    escenario_normal ;;
  seguridad) escenario_seguridad ;;
  operativo) escenario_operativo ;;
  latencia)  escenario_latencia ;;
  todo)      escenario_normal; escenario_seguridad; escenario_operativo ;;
  *) echo "Uso: $0 [todo|normal|seguridad|operativo|latencia]"; exit 1 ;;
esac

titulo "SIMULACIÓN FINALIZADA"
