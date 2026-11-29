import base64
import io
import math
import fitz  # PyMuPDF
import pandas as pd
import streamlit as st

st.set_page_config(page_title="PDF 分色自動度數工具", layout="wide")

PT_TO_MM = 25.4 / 72.0  # 1 PDF point = 0.352777... mm
ALLOWED_TYPES = {"Line", "PolyLine"}

# 只計算及顯示的 5 種主要顏色
MAIN_COLOR_MAP = {
    "#0255D6": "完成雙邊板",
    "#C243F3": "完成塞棉",
    "#FEB43F": "完成單邊板",
    "#FF4015": "完成起架",
    "#00FFFF": "未完成",
}

# 指定排頭位次序
PRIORITY_ORDER = {
    "完成雙邊板": 1,
    "完成塞棉": 2,
    "完成單邊板": 3,
    "完成起架": 4,
    "未完成": 5,
}


def make_color_swatch_uri(hex_color, is_dashed=False):
    """產生內嵌於表格的色塊圖片（實線顯示實色方塊，虛線顯示虛線條）"""
    if is_dashed:
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="52" height="22">'
            f'<rect x="1" y="1" width="50" height="20" rx="4" fill="#F8F9FA" stroke="#CCCCCC" stroke-width="1"/>'
            f'<line x1="6" y1="11" x2="46" y2="11" stroke="{hex_color}" stroke-width="4" stroke-dasharray="7,4"/>'
            f'</svg>'
        )
    else:
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="52" height="22">'
            f'<rect x="1" y="1" width="50" height="20" rx="4" fill="{hex_color}" '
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
    """只掃描指定頁面的 Line 及 PolyLine 註解，並區分實線／虛線"""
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

            # 判斷實線或虛線
            border = annot.border or {}
            dashes = border.get("dashes")
            is_dashed = bool(dashes and any(d > 0 for d in dashes))
            line_style = "虛線" if is_dashed else "實線"

            records.append(
                {
                    "頁數": page_num,
                    "類型": annot_type,
                    "線條樣式": line_style,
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


def render_style_section(df_sub, section_title, is_dashed, scale_label, section_height, editor_key):
    """獨立計算並顯示「實線」或「虛線 (Furring)」區塊（只含 5 種主色）"""
    st.subheader(section_title)

    if df_sub.empty:
        st.info("此類別暫無偵測到 5 種主要顏色的線條。")
        return pd.DataFrame()

    # 按顏色分組統計
    summary = (
        df_sub.groupby("顏色碼", as_index=False)
        .agg(
            基礎名稱=("基礎名稱", "first"),
            項目名稱=("項目名稱", "first"),
            線段數目=("圖面長度(mm)", "count"),
            實際總長_m=("實際長度(m)", "sum"),
            面積_m2=("面積(m²)", "sum"),
        )
    )

    total_length_m = summary["實際總長_m"].sum()
    total_area_m2 = summary["面積_m2"].sum()
    summary["佔總面積(%)"] = (summary["面積_m2"] / total_area_m2 * 100.0) if total_area_m2 > 0 else 0.0

    # 按指定頭位次序排序
    summary["_排序權重"] = summary["基礎名稱"].map(lambda name: PRIORITY_ORDER.get(name, 99))
    summary = (
        summary.sort_values(by=["_排序權重", "面積_m2"], ascending=[True, False])
        .drop(columns=["_排序權重", "基礎名稱"])
        .reset_index(drop=True)
    )

    # 加入色塊圖片欄
    summary.insert(0, "顏色", summary["顏色碼"].map(lambda c: make_color_swatch_uri(c, is_dashed=is_dashed)))

    # 該類別的獨立總計卡片
    m1, m2, m3 = st.columns(3)
    label_prefix = "Furring（虛線）" if is_dashed else "實線"
    m1.metric(f"{label_prefix}設定高度", f"{section_height:.2f} m")
    m2.metric(f"{label_prefix}工程總長度", f"{total_length_m:.2f} m")
    m3.metric(f"{label_prefix}工程總面積", f"{total_area_m2:.2f} m²")

    # 顏色圖例快速總覽
    swatch_items = []
    for _, row in summary.iterrows():
        border_style = f"2px dashed {row['顏色碼']}" if is_dashed else "1px solid #888"
        bg_style = "#F8F9FA" if is_dashed else row["顏色碼"]
        swatch_items.append(
            f"<span style='display:inline-flex;align-items:center;margin-right:18px;margin-bottom:10px;'>"
            f"<span style='width:20px;height:14px;background:{bg_style};display:inline-block;"
            f"border:{border_style};border-radius:3px;margin-right:6px;'></span>"
            f"<b>{row['項目名稱']}</b>：{row['面積_m2']:.2f} m²（{row['佔總面積(%)']:.1f}%）</span>"
        )
    st.markdown(" ".join(swatch_items), unsafe_allow_html=True)

    # 可編輯表格
    display_cols = ["顏色", "項目名稱", "線段數目", "實際總長_m", "面積_m2", "佔總面積(%)", "顏色碼"]
    edited_df = st.data_editor(
        summary[display_cols],
        use_container_width=True,
        hide_index=True,
        key=editor_key,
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

    # 準備匯出 Excel 用的表格
    export_df = edited_df.drop(columns=["顏色"]).copy()
    export_df.insert(1, "計算比例", scale_label)
    export_df.insert(2, "高度(m)", section_height)
    export_df = export_df.rename(
        columns={
            "實際總長_m": "實際總長(m)",
            "面積_m2": "面積(m²)",
        }
    )
    return export_df


# ================= 主介面 =================
st.title("📏 PDF 分色自動度數及面積統計（實線／虛線獨立計算）")
st.caption("只計算及顯示 5 種主要顏色的直線（Line）及折線（PolyLine），實線與虛線（Furring）各自獨立設定高度並計算面積。")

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

    # ================= 比例尺與獨立高度設定區 =================
    st.subheader("📐 比例尺與高度設定")
    scale_mode = st.radio(
        "選擇比例設定方式",
        ["手動輸入比例", "指定參考線顏色自動校準"],
        horizontal=True,
    )

    unique_colors = sorted(df_raw["顏色碼"].unique().tolist())
    ref_color = None
    scale_ratio = 100.0

    if scale_mode == "手動輸入比例":
        c1, c2, c3 = st.columns(3)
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
            solid_height = st.number_input(
                "實線牆身高度（米 m）",
                min_value=0.01,
                value=3.00,
                step=0.10,
                format="%.2f",
            )
        with c3:
            furring_height = st.number_input(
                "虛線 Furring 高度（米 m）",
                min_value=0.01,
                value=3.00,
                step=0.10,
                format="%.2f",
            )
    else:
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            ref_color = st.selectbox(
                "選擇參考線顏色",
                options=unique_colors,
                format_func=lambda c: f"{c} ({MAIN_COLOR_MAP.get(c, '其它顏色')})",
            )
        with c2:
            ref_real_m = st.number_input("參考線實際長度 (m)", min_value=0.01, value=6.0, step=0.5)
        with c3:
            solid_height = st.number_input(
                "實線牆身高度 (m)",
                min_value=0.01,
                value=3.00,
                step=0.10,
                format="%.2f",
            )
        with c4:
            furring_height = st.number_input(
                "虛線 Furring 高度 (m)",
                min_value=0.01,
                value=3.00,
                step=0.10,
                format="%.2f",
            )

        ref_df = df_raw[df_raw["顏色碼"] == ref_color]
        ref_mm = ref_df["圖面長度(mm)"].sum()
        if len(ref_df) > 1:
            st.warning(f"留意：偵測到 {len(ref_df)} 條 {ref_color} 線，將以其總長度作校準。")

        scale_ratio = (ref_real_m * 1000.0) / ref_mm if ref_mm > 0 else 100.0

    scale_label = f"1 : {scale_ratio:.2f}".rstrip("0").rstrip(".")
    st.info(
        f"當前比例：**{scale_label}**（圖面 1 mm ＝ 實際 {(scale_ratio / 1000.0):.4f} m）"
        f" ｜ 實線高度：**{solid_height:.2f} m** ｜ Furring 高度：**{furring_height:.2f} m**"
    )

    # ================= 只保留 5 種主要顏色並分別計面積 =================
    df_calc = df_raw[df_raw["顏色碼"].isin(MAIN_COLOR_MAP.keys())].copy()

    if df_calc.empty:
        st.warning("所選頁面中找不到任何 5 種主要顏色的線條。")
        st.stop()

    df_calc["基礎名稱"] = df_calc["顏色碼"].map(MAIN_COLOR_MAP)
    df_calc["項目名稱"] = df_calc.apply(
        lambda r: f"furring {r['基礎名稱']}" if r["線條樣式"] == "虛線" else r["基礎名稱"],
        axis=1,
    )
    df_calc["計算比例"] = scale_label
    df_calc["高度(m)"] = df_calc["線條樣式"].map(lambda s: furring_height if s == "虛線" else solid_height)
    df_calc["實際長度(m)"] = (df_calc["圖面長度(mm)"] * scale_ratio) / 1000.0
    df_calc["面積(m²)"] = df_calc["實際長度(m)"] * df_calc["高度(m)"]

    # 拆分為「實線」與「虛線」兩份資料
    df_solid = df_calc[df_calc["線條樣式"] == "實線"].copy()
    df_dashed = df_calc[df_calc["線條樣式"] == "虛線"].copy()

    st.divider()

    # 1. 實線獨立區塊
    export_solid = render_style_section(
        df_sub=df_solid,
        section_title=f"➖ 實線分色統計（比例 {scale_label} ｜ 高度 {solid_height:.2f} m）",
        is_dashed=False,
        scale_label=scale_label,
        section_height=solid_height,
        editor_key="solid_editor",
    )

    st.divider()

    # 2. 虛線 (Furring) 獨立區塊
    export_dashed = render_style_section(
        df_sub=df_dashed,
        section_title=f"┄ 虛線 Furring 分色統計（比例 {scale_label} ｜ 高度 {furring_height:.2f} m）",
        is_dashed=True,
        scale_label=scale_label,
        section_height=furring_height,
        editor_key="dashed_editor",
    )

    st.divider()

    # 匯出 Excel（只包含 5 種主要顏色）
    export_detail = df_calc[
        ["頁數", "類型", "線條樣式", "顏色碼", "項目名稱", "計算比例", "高度(m)", "實際長度(m)", "面積(m²)"]
    ]

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        if not export_solid.empty:
            export_solid.to_excel(writer, index=False, sheet_name="實線總匯")
        if not export_dashed.empty:
            export_dashed.to_excel(writer, index=False, sheet_name="虛線_Furring總匯")
        export_detail.to_excel(writer, index=False, sheet_name="逐條明細")

    st.download_button(
        label="📥 下載 Excel 報表 (.xlsx)",
        data=output.getvalue(),
        file_name=f"{uploaded_file.name.rsplit('.', 1)[0]}_實虛線面積統計.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    # 分頁明細與圖則預覽
    with st.expander("🔍 查看各頁明細與圖則預覽"):
        tab1, tab2 = st.tabs(["分頁統計", "圖則預覽"])
        with tab1:
            page_summary = (
                df_calc.groupby(["頁數", "線條樣式", "顏色碼", "基礎名稱", "項目名稱", "高度(m)"], as_index=False)
                .agg(
                    線段數目=("圖面長度(mm)", "count"),
                    實際總長_m=("實際長度(m)", "sum"),
                    面積_m2=("面積(m²)", "sum"),
                )
            )
            page_summary["_樣式權重"] = page_summary["線條樣式"].map(lambda s: 0 if s == "實線" else 1)
            page_summary["_排序權重"] = page_summary["基礎名稱"].map(lambda name: PRIORITY_ORDER.get(name, 99))
            page_summary = (
                page_summary.sort_values(
                    by=["頁數", "_樣式權重", "_排序權重", "面積_m2"],
                    ascending=[True, True, True, False],
                )
                .drop(columns=["_樣式權重", "_排序權重", "基礎名稱"])
                .reset_index(drop=True)
            )
            st.dataframe(
                page_summary,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "高度(m)": st.column_config.NumberColumn("高度 (m)", format="%.2f"),
                    "實際總長_m": st.column_config.NumberColumn("實際總長 (m)", format="%.2f"),
                    "面積_m2": st.column_config.NumberColumn("面積 (m²)", format="%.2f"),
                },
            )

        with tab2:
            preview_page = st.selectbox("選擇預覽頁數", options=selected_pages)
            img_bytes = render_page_image(pdf_bytes, preview_page)
            st.image(img_bytes, caption=f"第 {preview_page} 頁預覽", use_container_width=True)