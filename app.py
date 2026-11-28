import base64
import io
import math
import fitz  # PyMuPDF
import pandas as pd
import streamlit as st

st.set_page_config(page_title="PDF 分色自動度數工具", layout="wide")

PT_TO_MM = 25.4 / 72.0  # 1 PDF point = 0.352777... mm
ALLOWED_TYPES = {"Line", "PolyLine"}

# 預設顏色對照表
COLOR_MEANING_MAP = {
    "#0255D6": "完成雙邊板",
    "#C243F3": "完成塞棉",
    "#FEB43F": "完成單邊板",
    "#FF4015": "完成起架",
    "#00FFFF": "未完成",
    "#000000": "改了石膏磚",
    "#FFFFFF": "其它",
    "#FF0000": "其它",
    "#666666": "其它",
}

# 只計算總長度、總面積及百分比的 4 個核心項目
# 只計算總長度、總面積及百分比的 5 個項目
CORE_ITEMS = {"完成雙邊板", "完成塞棉", "完成單邊板", "完成起架", "未完成"}

# 指定排頭位次序（數字越細越排前）
PRIORITY_ORDER = {
    "完成雙邊板": 1,
    "完成塞棉": 2,
    "完成單邊板": 3,
    "完成起架": 4,
    "未完成": 5,
    "改了石膏磚": 6,
    "其它": 7,
}


def make_color_swatch_uri(hex_color):
    """產生內嵌於表格的色塊圖片 (SVG Base64)"""
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="48" height="22">'
        f'<rect x="1" y="1" width="46" height="20" rx="4" fill="{hex_color}" '
        f'stroke="#888888" stroke-width="1.5"/></svg>'
    )
    b64 = base64.b64encode(svg.encode("utf-8")).decode("utf-8")
    return f"data:image/svg+xml;base64,{b64}"


def rgb_to_hex(color_tuple):
    """將 PyMuPDF 的顏色數值 (0~1) 轉換為標準 #RRGGBB"""
    if not color_tuple:
        return "#000000"
    if len(color_tuple) == 1:  # Grayscale
        g = color_tuple[0]
        r, g, b = g, g, g
    elif len(color_tuple) == 3:  # RGB
        r, g, b = color_tuple
    elif len(color_tuple) == 4:  # CMYK
        c, m, y, k = color_tuple
        r = (1 - c) * (1 - k)
        g = (1 - m) * (1 - k)
        b = (1 - y) * (1 - k)
    else:
        return "#000000"

    r_i = max(0, min(255, int(round(r * 255))))
    g_i = max(0, min(255, int(round(g * 255))))
    b_i = max(0, min(255, int(round(b * 255))))
    return f"#{r_i:02X}{g_i:02X}{b_i:02X}"


def calc_polyline_length(points):
    """計算直線或折線點位的總長度 (pt)"""
    if not points or len(points) < 2:
        return 0.0
    total = 0.0
    for i in range(len(points) - 1):
        x1, y1 = points[i][0], points[i][1]
        x2, y2 = points[i + 1][0], points[i + 1][1]
        total += math.hypot(x2 - x1, y2 - y1)
    return total


def parse_pdf_lines(pdf_bytes, selected_pages):
    """只掃描指定頁面的 Line 及 PolyLine 註解"""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    records = []

    for page_num in selected_pages:
        page = doc[page_num - 1]
        annots = page.annots()
        if not annots:
            continue

        for annot in annots:
            annot_type = annot.type[1]
            if annot_type not in ALLOWED_TYPES:
                continue

            verts = annot.vertices
            length_pt = calc_polyline_length(verts)
            if length_pt <= 0:
                continue

            colors = annot.colors or {}
            stroke_color = colors.get("stroke") or colors.get("fill")
            hex_color = rgb_to_hex(stroke_color)

            records.append(
                {
                    "頁數": page_num,
                    "類型": annot_type,
                    "顏色碼": hex_color,
                    "圖面長度(mm)": length_pt * PT_TO_MM,
                }
            )

    doc.close()
    return pd.DataFrame(records)


def render_page_image(pdf_bytes, page_num, dpi=150):
    """將指定 PDF 頁面轉為圖片預覽"""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    page = doc[page_num - 1]
    pix = page.get_pixmap(dpi=dpi)
    img_bytes = pix.tobytes("png")
    doc.close()
    return img_bytes


# ================= 主介面 =================
st.title("📏 PDF 分色自動度數及面積統計")
st.caption("只計算 PDF Expert 畫出的直線（Line）及折線（PolyLine）。總長度、總面積及百分比僅統計 4 項核心進度。")

uploaded_file = st.file_uploader("上載 PDF 檔案", type=["pdf"])

if uploaded_file is not None:
    pdf_bytes = uploaded_file.getvalue()
    doc_info = fitz.open(stream=pdf_bytes, filetype="pdf")
    total_pages = len(doc_info)
    doc_info.close()

    with st.sidebar:
        st.header("📄 頁數篩選")
        all_pages = list(range(1, total_pages + 1))
        selected_pages = st.multiselect(
            "選擇要計算的頁數",
            options=all_pages,
            default=all_pages,
        )

    if not selected_pages:
        st.warning("請在左側選擇最少一頁進行計算。")
        st.stop()

    df_raw = parse_pdf_lines(pdf_bytes, selected_pages)

    if df_raw.empty:
        st.warning(
            "在所選頁面中找不到任何 Line 或 PolyLine 註解。\n\n"
            "請確認在 PDF Expert 儲存時沒有選擇「合併副本 (Flatten)」。"
        )
        st.stop()

    # ================= 比例尺與高度設定區 =================
    st.subheader("📐 比例尺與高度設定")
    scale_mode = st.radio(
        "選擇比例設定方式",
        ["手動輸入比例", "指定參考線顏色自動校準"],
        horizontal=True,
    )

    unique_colors = sorted(df_raw["顏色碼"].unique().tolist())
    exclude_ref_color = False
    ref_color = None
    scale_ratio = 100.0

    if scale_mode == "手動輸入比例":
        c1, c2, c3 = st.columns([2, 2, 3])
        with c1:
            scale_ratio = st.number_input(
                "輸入圖則比例（1 : X）",
                min_value=0.1,
                value=100.0,
                step=5.0,
                format="%.2f",
                help="例如 1:100 輸入 100；1:50 輸入 50",
            )
        with c2:
            wall_height = st.number_input(
                "輸入牆身高度（米 m）",
                min_value=0.01,
                value=3.00,
                step=0.10,
                format="%.2f",
            )
        with c3:
            st.info(
                f"當前設定：比例 **1 : {scale_ratio:g}** ｜ 高度 **{wall_height:.2f} m**\n\n"
                f"換算：圖面 1 mm ＝ 實際 {(scale_ratio / 1000.0):.4f} m"
            )
    else:
        c1, c2, c3, c4 = st.columns([2, 2, 2, 2])
        with c1:
            ref_color = st.selectbox(
                "選擇參考線顏色",
                options=unique_colors,
                format_func=lambda c: f"{c} ({COLOR_MEANING_MAP.get(c, '未定義')})",
            )
        with c2:
            ref_real_m = st.number_input("參考線實際長度 (m)", min_value=0.01, value=6.0, step=0.5)
        with c3:
            wall_height = st.number_input(
                "輸入牆身高度 (m)",
                min_value=0.01,
                value=3.00,
                step=0.10,
                format="%.2f",
            )
        with c4:
            st.write("")
            st.write("")
            exclude_ref_color = st.checkbox("從總計中排除參考線", value=True)

        ref_df = df_raw[df_raw["顏色碼"] == ref_color]
        ref_mm = ref_df["圖面長度(mm)"].sum()
        if len(ref_df) > 1:
            st.warning(f"留意：偵測到 {len(ref_df)} 條 {ref_color} 線，將以其總長度作校準。")

        scale_ratio = (ref_real_m * 1000.0) / ref_mm if ref_mm > 0 else 100.0

    scale_label = f"1 : {scale_ratio:.2f}".rstrip("0").rstrip(".")

    # ================= 計算長度、面積與百分比 =================
    df_calc = df_raw.copy()
    if exclude_ref_color and ref_color:
        df_calc = df_calc[df_calc["顏色碼"] != ref_color]

    df_calc["項目名稱"] = df_calc["顏色碼"].map(lambda c: COLOR_MEANING_MAP.get(c, "未定義"))
    df_calc["計算比例"] = scale_label
    df_calc["高度(m)"] = wall_height
    df_calc["實際長度(m)"] = (df_calc["圖面長度(mm)"] * scale_ratio) / 1000.0
    df_calc["面積(m²)"] = df_calc["實際長度(m)"] * wall_height

    # 按顏色分組統計
    summary = (
        df_calc.groupby("顏色碼", as_index=False)
        .agg(
            項目名稱=("項目名稱", "first"),
            線段數目=("圖面長度(mm)", "count"),
            實際總長_m=("實際長度(m)", "sum"),
            面積_m2=("面積(m²)", "sum"),
        )
    )

    # 僅統計 4 項核心進度作為總長度、總面積及百分比分母
    core_mask = summary["項目名稱"].isin(CORE_ITEMS)
    core_total_length_m = summary.loc[core_mask, "實際總長_m"].sum()
    core_total_area_m2 = summary.loc[core_mask, "面積_m2"].sum()

    def calc_core_pct(row):
        if row["項目名稱"] in CORE_ITEMS and core_total_area_m2 > 0:
            return (row["面積_m2"] / core_total_area_m2) * 100.0
        return None

    summary["佔總面積(%)"] = summary.apply(calc_core_pct, axis=1)

    # 按指定頭位次序排序，其餘按面積由大至小排
    summary["_排序權重"] = summary["項目名稱"].map(lambda name: PRIORITY_ORDER.get(name, 99))
    summary = (
        summary.sort_values(by=["_排序權重", "面積_m2"], ascending=[True, False])
        .drop(columns=["_排序權重"])
        .reset_index(drop=True)
    )

    # 加入色塊圖片欄放最前
    summary.insert(0, "顏色", summary["顏色碼"].map(make_color_swatch_uri))

    st.divider()

    # 頂部總覽指標（只計 4 項核心工程）
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("當前計算比例", scale_label)
    col2.metric("設定高度", f"{wall_height:.2f} m")
    col3.metric("5項工程總長度", f"{core_total_length_m:.2f} m")
    col4.metric("5項工程總面積", f"{core_total_area_m2:.2f} m²")

    st.divider()

    # 顏色圖例快速總覽
    st.subheader(f"🎨 分色進度及面積總匯（比例 {scale_label} ｜ 高度 {wall_height:.2f} m）")
    swatch_items = []
    for _, row in summary.iterrows():
        pct_text = f"（{row['佔總面積(%)']:.1f}%）" if pd.notna(row["佔總面積(%)"]) else "（不計入總數）"
        swatch_items.append(
            f"<span style='display:inline-flex;align-items:center;margin-right:18px;margin-bottom:10px;'>"
            f"<span style='width:18px;height:18px;background:{row['顏色碼']};display:inline-block;"
            f"border:1px solid #888;border-radius:3px;margin-right:6px;'></span>"
            f"<b>{row['項目名稱']}</b>：{row['面積_m2']:.2f} m²{pct_text}</span>"
        )
    st.markdown(" ".join(swatch_items), unsafe_allow_html=True)

    # 顯示及可編輯表格
    display_cols = ["顏色", "項目名稱", "線段數目", "實際總長_m", "面積_m2", "佔總面積(%)", "顏色碼"]
    edited_summary = st.data_editor(
        summary[display_cols],
        use_container_width=True,
        hide_index=True,
        column_config={
            "顏色": st.column_config.ImageColumn("顏色", width="small"),
            "項目名稱": st.column_config.TextColumn("項目名稱（可編輯）"),
            "線段數目": st.column_config.NumberColumn("線段數目", disabled=True),
            "實際總長_m": st.column_config.NumberColumn("實際總長 (m)", format="%.2f", disabled=True),
            "面積_m2": st.column_config.NumberColumn("面積 (m²)", format="%.2f", disabled=True),
            "佔總面積(%)": st.column_config.NumberColumn("佔總面積 (%)", format="%.1f%%", disabled=True),
            "顏色碼": st.column_config.TextColumn("顏色碼", disabled=True),
        },
    )

    # 匯出 Excel
    export_summary = edited_summary.drop(columns=["顏色"]).copy()
    export_summary.insert(1, "計算比例", scale_label)
    export_summary.insert(2, "高度(m)", wall_height)
    export_summary = export_summary.rename(
        columns={
            "實際總長_m": "實際總長(m)",
            "面積_m2": "面積(m²)",
        }
    )

    export_detail = df_calc[["頁數", "類型", "顏色碼", "項目名稱", "計算比例", "高度(m)", "實際長度(m)", "面積(m²)"]]

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        export_summary.to_excel(writer, index=False, sheet_name="分色總匯")
        export_detail.to_excel(writer, index=False, sheet_name="逐條明細")

    st.download_button(
        label="📥 下載 Excel 報表 (.xlsx)",
        data=output.getvalue(),
        file_name=f"{uploaded_file.name.rsplit('.', 1)[0]}_面積統計.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    # 分頁明細與圖則預覽
    with st.expander("🔍 查看各頁明細與圖則預覽"):
        tab1, tab2 = st.tabs(["分頁統計", "圖則預覽"])
        with tab1:
            page_summary = (
                df_calc.groupby(["頁數", "顏色碼", "項目名稱"], as_index=False)
                .agg(
                    線段數目=("圖面長度(mm)", "count"),
                    實際總長_m=("實際長度(m)", "sum"),
                    面積_m2=("面積(m²)", "sum"),
                )
            )
            page_summary["_排序權重"] = page_summary["項目名稱"].map(lambda name: PRIORITY_ORDER.get(name, 99))
            page_summary = (
                page_summary.sort_values(by=["頁數", "_排序權重", "面積_m2"], ascending=[True, True, False])
                .drop(columns=["_排序權重"])
                .reset_index(drop=True)
            )
            st.dataframe(
                page_summary,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "實際總長_m": st.column_config.NumberColumn("實際總長 (m)", format="%.2f"),
                    "面積_m2": st.column_config.NumberColumn("面積 (m²)", format="%.2f"),
                },
            )

        with tab2:
            preview_page = st.selectbox("選擇預覽頁數", options=selected_pages)
            img_bytes = render_page_image(pdf_bytes, preview_page)
            st.image(img_bytes, caption=f"第 {preview_page} 頁預覽", use_container_width=True)