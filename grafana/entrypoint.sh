#!/bin/sh
# Copia el provisioning a un directorio temporal y sustituye el Chat ID de Telegram
# antes de iniciar Grafana. Es necesario porque Grafana convierte en número las
# variables de entorno numéricas ($TELEGRAM_CHAT_ID) y el campo chatid exige texto.
# Así el Chat ID solo vive en el .env y nunca en el repositorio.
set -e

if [ -z "$TELEGRAM_CHAT_ID" ]; then
  echo "ERROR: TELEGRAM_CHAT_ID no está definido en el .env" >&2
  exit 1
fi

rm -rf /tmp/provisioning
cp -r /provisioning-src /tmp/provisioning
sed -i "s|__TELEGRAM_CHAT_ID__|${TELEGRAM_CHAT_ID}|g" /tmp/provisioning/alerting/01-contact-points.yml

exec /run.sh "$@"
