import base64
import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DIST_DIR = Path("dist")


def get_demo_data() -> pd.DataFrame:
    """Синтетический датасет (14 дней) для проверки ELT-пайплайна и шифрования."""
    dates = pd.date_range("2026-12-15", periods=14, freq="D")
    rows = [
        # (d1_c1, d1_c2, d1_focus, d2_c1, d2_c2, d2_c3, d2_focus)
        (34, 780, 12, 26, 540, 110, 390),
        (41, 740, 15, 29, 575, 118, 412),
        (55, 810, 18, 31, 600, 125, 430),
        (28, 920, 14, 22, 620, 130, 445),
        (24, 860, 11, 20, 580, 115, 405),
        (0, 310, 4, 0, 145, 62, 105),
        (0, 220, 2, 0, 95, 44, 70),
        (38, 805, 16, 27, 560, 122, 410),
        (33, 765, 13, 25, 535, 116, 388),
        (46, 845, 19, 32, 610, 134, 452),
        (39, 790, 15, 28, 590, 128, 425),
        (31, 880, 17, 24, 605, 121, 438),
        (0, 295, 3, 0, 130, 58, 96),
        (0, 215, 2, 0, 90, 40, 68),
    ]
    df = pd.DataFrame(
        rows,
        columns=[
            "d1_fz59", "d1_kc", "d1_focus",
            "d2_fz59", "d2_kc", "d2_off", "d2_focus",
        ],
    )
    df.insert(0, "report_date", dates.strftime("%Y-%m-%d"))
    return df


def build_domain_mart(raw_df: pd.DataFrame, domain_key: str) -> list[dict]:
    """Расчёт витрины, дельт и 7-дневного скользящего окна через DuckDB SQL."""
    if domain_key == "d1":
        base_sql = """
            SELECT
                report_date,
                d1_fz59 AS fz59,
                d1_kc AS kc,
                0 AS offices,
                (d1_fz59 + d1_kc) AS total_appeals,
                d1_focus AS focus_topic
            FROM raw_df
        """
    else:
        base_sql = """
            SELECT
                report_date,
                d2_fz59 AS fz59,
                d2_kc AS kc,
                d2_off AS offices,
                (d2_fz59 + d2_kc + d2_off) AS total_appeals,
                d2_focus AS focus_topic
            FROM raw_df
        """

    query = f"""
    WITH base AS (
        {base_sql}
    ),
    rolling AS (
        SELECT
            report_date,
            fz59,
            kc,
            offices,
            total_appeals,
            focus_topic,
            LAG(total_appeals, 1) OVER (ORDER BY report_date) AS prev_day_total,
            LAG(focus_topic, 1)   OVER (ORDER BY report_date) AS prev_day_focus,
            SUM(total_appeals) OVER (
                ORDER BY report_date
                ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
            ) AS roll7_total,
            SUM(fz59) OVER (
                ORDER BY report_date
                ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
            ) AS roll7_fz59,
            SUM(kc) OVER (
                ORDER BY report_date
                ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
            ) AS roll7_kc,
            SUM(offices) OVER (
                ORDER BY report_date
                ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
            ) AS roll7_offices,
            SUM(focus_topic) OVER (
                ORDER BY report_date
                ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
            ) AS roll7_focus
        FROM base
    )
    SELECT
        report_date,
        fz59,
        kc,
        offices,
        total_appeals,
        focus_topic,
        prev_day_total,
        prev_day_focus,
        roll7_total,
        roll7_fz59,
        roll7_kc,
        roll7_offices,
        roll7_focus,
        LAG(roll7_total, 7) OVER (ORDER BY report_date) AS prev_roll7_total,
        LAG(roll7_focus, 7) OVER (ORDER BY report_date) AS prev_roll7_focus
    FROM rolling
    ORDER BY report_date
    """

    con = duckdb.connect(":memory:")
    con.register("raw_df", raw_df)
    mart_df = con.execute(query).df()
    con.close()

    # Заменяем NaN на None для строгого JSON (без невалидных NaN)
    records = []
    for row in mart_df.to_dict(orient="records"):
        clean = {}
        for k, v in row.items():
            if pd.isna(v):
                clean[k] = None
            elif isinstance(v, (int, float)) and k != "report_date":
                clean[k] = int(v)
            else:
                clean[k] = v
        records.append(clean)
    return records


def encrypt_payload(payload: dict, passphrase: str) -> dict:
    """Шифрование витрины алгоритмом AES-256-GCM (совместимо с Web Crypto API)."""
    key = hashlib.sha256(passphrase.encode("utf-8")).digest()
    iv = os.urandom(12)
    plaintext = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ct_with_tag = AESGCM(key).encrypt(iv, plaintext, None)
    return {
        "v": 1,
        "alg": "AES-256-GCM",
        "iv": base64.b64encode(iv).decode("ascii"),
        "ct": base64.b64encode(ct_with_tag).decode("ascii"),
    }


def main() -> None:
    passphrase = os.environ.get("DASHBOARD_KEY", "").strip()
    if not passphrase:
        raise RuntimeError("Не задана переменная окружения DASHBOARD_KEY.")

    raw_df = get_demo_data()

    payload = {
        "meta": {
            "title": "Оперативный мониторинг обращений",
            "subtitle": "Прототип v0.2 (синтетические данные, DuckDB SQL + Static BI)",
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        },
        "domains": {
            "d1": {
                "label": "Направление А (ЖКУ)",
                "short": "ЖКУ",
                "focus_title": "Вопросы по ЕПД",
                "has_offices": False,
                "rows": build_domain_mart(raw_df, "d1"),
            },
            "d2": {
                "label": "Направление Б (СКЛ)",
                "short": "СКЛ",
                "focus_title": "Ключевая тема",
                "has_offices": True,
                "rows": build_domain_mart(raw_df, "d2"),
            },
        },
    }

    DIST_DIR.mkdir(parents=True, exist_ok=True)

    encrypted = encrypt_payload(payload, passphrase)
    (DIST_DIR / "data.enc.json").write_text(
        json.dumps(encrypted, separators=(",", ":")),
        encoding="utf-8",
    )

    # Полный запрет индексации поисковиками
    (DIST_DIR / "robots.txt").write_text(
        "User-agent: *\nDisallow: /\n",
        encoding="utf-8",
    )

    # Отключаем Jekyll на GitHub Pages
    (DIST_DIR / ".nojekyll").write_text("", encoding="utf-8")

    # Копируем фронтенд
    shutil.copyfile("index.html", DIST_DIR / "index.html")
    print(f"Build OK: {DIST_DIR / 'data.enc.json'} ({(DIST_DIR / 'data.enc.json').stat().st_size} bytes)")


if __name__ == "__main__":
    main()
