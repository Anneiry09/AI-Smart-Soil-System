from typing import Dict, List, Tuple

SAMPLE_TYPES_META: Dict[str, Dict[str, str]] = {
    "field_soil": {
        "label": "Đất vườn thật",
        "description": "Mẫu đất đo trực tiếp tại vườn cây trồng thực tế.",
    },
    "test_soil": {
        "label": "Đất test",
        "description": "Mẫu đất thử nghiệm / pha chế kiểm chuẩn độ ẩm, pH, mặn hoặc phân bón.",
    },
    "test_solution": {
        "label": "Dung dịch test",
        "description": "Dung dịch thử nghiệm đa môi trường (nước khoáng, NaOH loãng, giấm/axit nhẹ, nước cất).",
    },
}


def classify_sample_conditions(
    *,
    sample_type: str,
    moisture: float,
    temperature: float,
    ec: float,
    ph: float,
) -> Tuple[List[str], str]:
    """
    Tự động gắn nhãn tình trạng sau khi có dữ liệu đo lên:
    - Với Đất (field_soil / test_soil): Đất mặn, Đất lợ / EC cao, Đất chua nặng (phèn),
      Đất chua, Đất kiềm, Đất khô, Đất úng / rất ướt, Nghèo dinh dưỡng, Đất tốt / Cân bằng.
    - Với Dung dịch test (test_solution): Dung dịch chua (axit), Dung dịch trung tính,
      Dung dịch kiềm (NaOH/bazơ), EC khoáng nền / cao / mặn.
    """
    tags: List[str] = []

    if sample_type == "test_solution":
        if ph < 5.5:
            tags.append("Dung dịch chua (axit)")
        elif ph <= 7.5:
            tags.append("Dung dịch trung tính")
        else:
            tags.append("Dung dịch kiềm (NaOH/bazơ)")

        if ec < 50:
            tags.append("EC rất thấp (nước cất)")
        elif ec <= 500:
            tags.append("EC khoáng nền (nước khoáng)")
        elif ec < 2000:
            tags.append("EC khoáng cao")
        else:
            tags.append("Dung dịch mặn / ion rất cao")

        summary = f"Mẫu dung dịch test: {', '.join(tags)} (pH={ph:.1f}, EC={ec:.0f} µS/cm)."
        return tags, summary

    if ec >= 2000:
        tags.append("Đất mặn")
    elif ec >= 1500:
        tags.append("Đất lợ / EC cao")
    elif ec < 300:
        tags.append("Nghèo dinh dưỡng")

    if ph < 5.0:
        tags.append("Đất chua nặng (phèn)")
    elif ph < 5.8:
        tags.append("Đất chua")
    elif ph > 7.5:
        tags.append("Đất kiềm")

    if moisture < 15:
        tags.append("Đất quá khô (lưu ý sai số đo)")
    elif moisture < 30:
        tags.append("Đất khô")
    elif moisture > 75:
        tags.append("Đất úng / rất ướt")

    if temperature > 35:
        tags.append("Nhiệt độ đất cao")

    if not tags:
        tags.append("Đất tốt / Cân bằng")

    prefix = "Đất vườn thật" if sample_type == "field_soil" else "Đất test"
    summary = f"{prefix}: {', '.join(tags)} (pH={ph:.1f}, EC={ec:.0f} µS/cm, Ẩm={moisture:.1f}%)."
    return tags, summary
