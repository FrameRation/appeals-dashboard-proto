import duckdb
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(
    page_title="Мониторинг обращений (ЖКУ / СКЛ) — Прототип",
    layout="wide",
    initial_sidebar_state="collapsed",
)


@st.cache_data
def get_demo_data() -> pd.DataFrame:
    """Синтетический датасет (14 дней) в структуре витрины ЖКУ/СКЛ для теста сети."""
    dates = pd.date_range("2026-12-15", periods=14, freq="D")
    rows = [
        # (zku_59, zku_kc, zku_epd, skl_59, skl_kc, skl_off, skl_key)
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
            "zku_59", "zku_kc", "zku_epd",
            "skl_59", "skl_kc", "skl_off", "skl_key",
        ],
    )
    df.insert(0, "report_date", dates.strftime("%Y-%m-%d"))
    return df


@st.cache_data
def build_mart(raw_df: pd.DataFrame, domain: str) -> pd.DataFrame:
    """Расчёт витрины и скользящих окон через in-memory SQL (DuckDB)."""
    if domain == "ЖКУ":
        base_sql = """
            SELECT
                report_date,
                zku_59 AS fz59,
                zku_kc AS kc,
                0 AS offices,
                (zku_59 + zku_kc) AS total_appeals,
                zku_epd AS focus_topic
            FROM raw_df
        """
    else:
        base_sql = """
            SELECT
                report_date,
                skl_59 AS fz59,
                skl_kc AS kc,
                skl_off AS offices,
                (skl_59 + skl_kc + skl_off) AS total_appeals,
                skl_key AS focus_topic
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
        *,
        LAG(roll7_total, 7) OVER (ORDER BY report_date) AS prev_roll7_total,
        LAG(roll7_focus, 7) OVER (ORDER BY report_date) AS prev_roll7_focus
    FROM rolling
    ORDER BY report_date
    """
    con = duckdb.connect(":memory:")
    con.register("raw_df", raw_df)
    res = con.execute(query).df()
    con.close()
    return res


def fmt_int(val: float) -> str:
    return f"{int(round(val)):,}".replace(",", " ")


def fmt_delta(curr: float, prev: float) -> str | None:
    if pd.isna(prev) or prev == 0:
        return None
    pct = (curr - prev) / prev * 100
    return f"{pct:+.1f}%"


# ==================== UI ====================
st.title("Мониторинг обращений — Прототип (v0.1)")
st.caption("Тестовые синтетические данные. Проверка доступности Streamlit, WebSocket и графиков на ПК и телефоне.")

raw_df = get_demo_data()

col_dom, col_mode, col_date = st.columns([1.2, 1.4, 1.4])
with col_dom:
    domain = st.radio("Направление", ["ЖКУ", "СКЛ"], horizontal=True)
with col_mode:
    mode = st.radio("Режим", ["День", "Неделя (7 дн.)"], horizontal=True)

mart = build_mart(raw_df, domain)
available_dates = mart["report_date"].tolist()

with col_date:
    selected_date = st.selectbox(
        "Отчётная дата",
        options=available_dates,
        index=len(available_dates) - 1,
    )

row = mart.loc[mart["report_date"] == selected_date].iloc[0]

if mode == "День":
    kpi_total = row["total_appeals"]
    prev_total = row["prev_day_total"]
    kpi_focus = row["focus_topic"]
    prev_focus = row["prev_day_focus"]
    kpi_kc = row["kc"]
    kpi_fz = row["fz59"]
    kpi_off = row["offices"]
    period_label = f"за {selected_date}"
else:
    kpi_total = row["roll7_total"]
    prev_total = row["prev_roll7_total"]
    kpi_focus = row["roll7_focus"]
    prev_focus = row["prev_roll7_focus"]
    kpi_kc = row["roll7_kc"]
    kpi_fz = row["roll7_fz59"]
    kpi_off = row["roll7_offices"]
    period_label = f"за 7 дней по {selected_date}"

focus_title = "Вопросы по ЕПД" if domain == "ЖКУ" else "Ключевая тема"
focus_share = (kpi_focus / kpi_total * 100) if kpi_total > 0 else 0.0

st.subheader(f"{domain}: сводка {period_label}")

m1, m2, m3 = st.columns(3)
m1.metric("Всего обращений", fmt_int(kpi_total), fmt_delta(kpi_total, prev_total))
m2.metric(focus_title, fmt_int(kpi_focus), fmt_delta(kpi_focus, prev_focus))
m3.metric(f"Доля «{focus_title}»", f"{focus_share:.1f}%")

# График динамики по каналам
fig = go.Figure()
fig.add_bar(x=mart["report_date"], y=mart["kc"], name="Контакт-центр")
fig.add_bar(x=mart["report_date"], y=mart["fz59"], name="59 ФЗ")
if domain == "СКЛ":
    fig.add_bar(x=mart["report_date"], y=mart["offices"], name="Клиентские офисы")

fig.add_scatter(
    x=mart["report_date"],
    y=mart["focus_topic"],
    name=focus_title,
    mode="lines+markers",
    line=dict(width=2.5),
)
fig.update_layout(
    barmode="stack",
    height=380,
    margin=dict(l=10, r=10, t=30, b=10),
    legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
    xaxis_title=None,
    yaxis_title="Обращений",
)
st.plotly_chart(fig, width="stretch")

# Компактная таблица разбивки по каналам за выбранный период
channels = [
    {"Канал": "Контакт-центр", "Обращений": int(kpi_kc)},
    {"Канал": "59 ФЗ", "Обращений": int(kpi_fz)},
]
if domain == "СКЛ":
    channels.append({"Канал": "Клиентские офисы", "Обращений": int(kpi_off)})

st.dataframe(pd.DataFrame(channels), width="stretch", hide_index=True)
