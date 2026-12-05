"""PMI sidebar with explicit provenance and no numerical fallback."""

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import streamlit as st

from pmi import ISM_REPORTS_URL, pmi_trend, shift_month


def render_pmi_sidebar(info, error=None):
    st.sidebar.markdown(f"[🔗 美國 ISM 製造業 PMI 官方月報]({ISM_REPORTS_URL})")
    st.sidebar.markdown("**📊 最近三期已公布 PMI（依資料所屬月份）**")
    if info:
        observations = info["observations"]
        st.sidebar.success("已自動取得三個連續月份的 ISM 製造業 PMI")
        st.sidebar.table({"資料月份": [o["month"] for o in observations],
                          "PMI": [o["value"] for o in observations]})
        fetched_at = datetime.fromisoformat(info["fetched_at"]).astimezone(ZoneInfo("Asia/Taipei"))
        st.sidebar.caption(f"來源：[{info['source_label']}]({info['source_url']})｜擷取時間：{fetched_at:%Y-%m-%d %H:%M} 台灣時間")
        if info["pending_release"]:
            st.sidebar.warning("尚未取得上個曆月的報告；目前顯示較早的三期，暫停自動 PMI 判讀。")
        if info["warnings"]:
            st.sidebar.caption("部分 PMI 來源讀取失敗；目前使用上列來源。")
        months = [o["month"] for o in observations]
        defaults = [o["value"] for o in observations]
    else:
        st.sidebar.warning("PMI 自動抓取失敗。未代入歷史預設值，相關景氣判讀待核實。")
        with st.sidebar.expander("PMI 擷取診斷"):
            st.write(error or "未取得三期資料")
        latest = shift_month(datetime.now(timezone.utc).date().replace(day=1), -1)
        months = [shift_month(latest, offset).isoformat()[:7] for offset in (-2, -1, 0)]
        defaults = [None, None, None]

    manual = st.sidebar.checkbox("手動覆寫 PMI（三期皆須填入）", value=False)
    if manual:
        latest_month = st.sidebar.date_input("最新一期資料月份（非發布月份）",
                                            value=date.fromisoformat(months[-1] + "-01"))
        months = [shift_month(latest_month, offset).isoformat()[:7] for offset in (-2, -1, 0)]
        st.sidebar.warning("目前使用手動輸入值；請自行核對官方來源與資料月份。")

    values = []
    signature = str((months, defaults, manual))
    for column, month, default in zip(st.sidebar.columns(3), months, defaults):
        with column:
            values.append(st.number_input(
                f"{month} PMI", min_value=0.1, max_value=100.0,
                value=default, step=0.1, format="%.1f", disabled=not manual,
                key=f"pmi:{signature}:{month}",
            ))
    trend = pmi_trend(values)
    if not manual and (not info or info["pending_release"]):
        trend = "Unavailable"
    if manual and latest_month >= datetime.now(timezone.utc).date().replace(day=1):
        st.sidebar.error("PMI 資料月份必須是已完成的月份。")
        trend = "Unavailable"
    labels = {"Up": "🟢 Up (上升)", "Down": "🔴 Down (下降)",
              "Flat": "⚪ Flat (震盪)", "Unavailable": "待核實（資料不足或尚未更新）"}
    st.sidebar.info(f"PMI {'手動值' if manual else '自動'}趨勢判斷：{labels[trend]}")
    with st.sidebar.expander("📚 PMI 趨勢判斷原理", expanded=False):
        st.markdown("最新一期 > 前一期 **且** 最新一期 > 前兩期 → Up。\n\n"
                    "最新一期 < 前一期 **且** 最新一期 < 前兩期 → Down。\n\n"
                    "其餘 → Flat（震盪）；缺期或過期 → 待核實。三期趨勢與單月增減分開解讀。")
    return (values if trend != "Unavailable" else [None, None, None]), trend
