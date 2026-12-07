#!/usr/bin/env bash
set -euo pipefail

# Script sao lưu PostgreSQL tự động (chạy qua cron 02:00 sáng)
# Yêu cầu: chạy bằng Docker container 'smart_soil_postgres' hoặc đã cấu hình ~/.pgpass (chmod 600)

BACKUP_DIR="/var/backups/smart-soil"
RETENTION_DAYS=7
TIMESTAMP="$(date +%Y-%m-%d_%H%M%S)"
DB_NAME="${POSTGRES_DB:-smart_soil}"
DB_USER="${POSTGRES_USER:-soil_user}"

mkdir -p "$BACKUP_DIR"

if docker ps --format '{{.Names}}' | grep -q '^smart_soil_postgres$'; then
  docker exec -t smart_soil_postgres pg_dump -U "$DB_USER" -d "$DB_NAME" -Fc > "$BACKUP_DIR/smart_soil_${TIMESTAMP}.dump"
else
  # Non-interactive qua ~/.pgpass (chmod 600 ~/.pgpass)
  pg_dump -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -Fc -f "$BACKUP_DIR/smart_soil_${TIMESTAMP}.dump"
fi

# Dọn bản sao lưu cũ hơn 7 ngày
find "$BACKUP_DIR" -type f -name "smart_soil_*.dump" -mtime +"$RETENTION_DAYS" -delete
echo "[OK] Backup completed: $BACKUP_DIR/smart_soil_${TIMESTAMP}.dump"
