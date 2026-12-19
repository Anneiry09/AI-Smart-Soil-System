"""TDD tests cho Task 1: migration 0014 offline sync columns trên SoilBatch và calibration_config trên /devices/my."""

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.modules.telemetry.models import SoilBatch
from tests.conftest import create_auth_user, seed_devices_for_user


@pytest.fixture()
def seeded_device_owner(db_session):
    user, _ = create_auth_user(db_session, email="offline-owner@smartsoil.vn")
    devices = seed_devices_for_user(db_session, user, "ESP32_OFFLINE_01")
    device, _ = devices["ESP32_OFFLINE_01"]
    return device, user


@pytest.fixture()
def auth_headers_and_calibrated_device(db_session):
    user, headers = create_auth_user(db_session, email="calibrated-owner@smartsoil.vn")
    devices = seed_devices_for_user(db_session, user, "ESP32_CAL_01")
    device, _ = devices["ESP32_CAL_01"]
    device.calibration_config = {"ph_offset": 0.25, "ph_scale": 1.0, "ec_scale": 1.05}
    db_session.commit()
    db_session.refresh(device)
    return headers, device.device_id


def test_soil_batch_offline_columns_and_unique_uuid(db_session, seeded_device_owner):
    device, user = seeded_device_owner

    # Mặc định ingestion_source='ONLINE_WIFI', client_batch_uuid=None (cho phép nhiều NULL)
    online_1 = SoilBatch(
        device_id=device.device_id,
        owner_user_id=user.id,
        control_epoch=1,
        batch_seq=0,
    )
    online_2 = SoilBatch(
        device_id=device.device_id,
        owner_user_id=user.id,
        control_epoch=1,
        batch_seq=1,
    )
    db_session.add_all([online_1, online_2])
    db_session.commit()
    db_session.refresh(online_1)
    assert online_1.ingestion_source == "ONLINE_WIFI"
    assert online_1.client_batch_uuid is None

    # Bản ghi OFFLINE_BLE kèm client_batch_uuid hợp lệ
    batch_uuid = str(uuid.uuid4())
    b1 = SoilBatch(
        device_id=device.device_id,
        owner_user_id=user.id,
        control_epoch=0,
        batch_seq=0,
        client_batch_uuid=batch_uuid,
        ingestion_source="OFFLINE_BLE",
    )
    db_session.add(b1)
    db_session.commit()
    db_session.refresh(b1)
    assert b1.ingestion_source == "OFFLINE_BLE"
    assert b1.client_batch_uuid == batch_uuid

    # Trùng client_batch_uuid phải ném IntegrityError (unique index uq_soil_batches_client_batch_uuid)
    b2 = SoilBatch(
        device_id=device.device_id,
        owner_user_id=user.id,
        control_epoch=0,
        batch_seq=1,
        client_batch_uuid=batch_uuid,
        ingestion_source="OFFLINE_BLE",
    )
    db_session.add(b2)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Ràng buộc CHECK ck_soil_batches_ingestion_source chặn nguồn không hợp lệ
    b_invalid = SoilBatch(
        device_id=device.device_id,
        owner_user_id=user.id,
        control_epoch=0,
        batch_seq=2,
        client_batch_uuid=str(uuid.uuid4()),
        ingestion_source="INVALID_SOURCE",
    )
    db_session.add(b_invalid)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_devices_my_returns_calibration_config(client, auth_headers_and_calibrated_device):
    headers, device_id = auth_headers_and_calibrated_device
    res = client.get("/api/v1/devices/my", headers=headers)
    assert res.status_code == 200
    dev = next(d for d in res.json()["devices"] if d["device_id"] == device_id)
    assert dev["calibration_config"] == {"ph_offset": 0.25, "ph_scale": 1.0, "ec_scale": 1.05}
