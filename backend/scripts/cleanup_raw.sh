#!/usr/bin/env bash
set -euo pipefail

# Script dọn dữ liệu đo thô đã chốt trung vị quá hạn lưu trữ (mặc định 14 ngày)
# Chỉ xóa raw_telemetry_records có median_record_id IS NOT NULL;
# tuyệt đối KHÔNG chạm telemetry_records, ai_evaluations hoặc mẫu thô đang gom (median_record_id IS NULL).
# Hỗ trợ: --dry-run (chỉ đếm số dòng đủ điều kiện xóa, không thực thi DELETE)

DRY_RUN=false
for arg in "$@"; do
  case "$arg" in
    --dry-run)
      DRY_RUN=true
      ;;
    -h|--help)
      echo "Usage: $0 [--dry-run]"
      echo "Env vars: RAW_RETENTION_DAYS (default: 14), POSTGRES_DB (default: smart_soil), POSTGRES_USER (default: soil_user)"
      exit 0
      ;;
    *)
      echo "[ERROR] Unknown argument: $arg" >&2
      exit 1
      ;;
  esac
done

RETENTION_DAYS="${RAW_RETENTION_DAYS:-14}"
DB_NAME="${POSTGRES_DB:-smart_soil}"
DB_USER="${POSTGRES_USER:-soil_user}"

if [[ ! "$RETENTION_DAYS" =~ ^[1-9][0-9]*$ ]]; then
  echo "[ERROR] RAW_RETENTION_DAYS must be a positive integer (got: '$RETENTION_DAYS')" >&2
  exit 1
fi

run_psql() {
  local sql="$1"
  if command -v docker >/dev/null 2>&1 && docker ps --format '{{.Names}}' 2>/dev/null | grep -x 'smart_soil_postgres' >/dev/null; then
    docker exec -i smart_soil_postgres psql -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME" -c "$sql"
  else
    # Non-interactive qua ~/.pgpass (chmod 600 ~/.pgpass)
    psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -c "$sql"
  fi
}

if [[ "$DRY_RUN" == "true" ]]; then
  echo "[DRY-RUN] Counting consumed raw_telemetry_records older than ${RETENTION_DAYS} days in DB '${DB_NAME}'..."
  run_psql "SELECT COUNT(*) AS eligible_rows FROM raw_telemetry_records WHERE median_record_id IS NOT NULL AND created_at < NOW() - INTERVAL '${RETENTION_DAYS} days';"
else
  echo "[INFO] Deleting consumed raw_telemetry_records older than ${RETENTION_DAYS} days in DB '${DB_NAME}'..."
  run_psql "DELETE FROM raw_telemetry_records WHERE median_record_id IS NOT NULL AND created_at < NOW() - INTERVAL '${RETENTION_DAYS} days';"
  echo "[OK] Raw telemetry retention cleanup completed (${RETENTION_DAYS} days)."
fi
