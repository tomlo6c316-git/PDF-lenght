import io
import math
import fitz  # PyMuPDF
import pandas as pd
import streamlit as st

st.set_page_config(page_title="PDF 分色自動度數工具", layout="wide")

PT_TO_MM = 25.4 / 72.0  # 1 PDF point = 0.352777... mm
M_TO_FT = 3.2808399
ALLOWED_TYPES = {"Line", "PolyLine"}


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
                    "圖面長度(pt)": length_pt,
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
st.title("📏 PDF 分色自動度數（Line / PolyLine）")
st.caption("只計算 PDF Expert 畫出的直線（Line）及折線（PolyLine），自動按顏色加總長度。")

uploaded_file = st.file_uploader("上載 PDF 檔案", type=["pdf"])

if uploaded_file is not None:
    pdf_bytes = uploaded_file.getvalue()
    doc_info = fitz.open(stream=pdf_bytes, filetype="pdf")
    total_pages = len(doc_info)
    doc_info.close()

    # 頁數選擇放在側邊欄（預設全選）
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

    # 解析 Line 與 PolyLine
    df_raw = parse_pdf_lines(pdf_bytes, selected_pages)

    if df_raw.empty:
        st.warning(
            "在所選頁面中找不到任何 Line 或 PolyLine 註解。\n\n"
            "請確認在 PDF Expert 儲存時沒有選擇「合併副本 (Flatten)」。"
        )
        st.stop()

    # ================= 比例尺設定區（主畫面直接操作） =================
    st.subheader("📐 比例尺設定")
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
        c1, c2 = st.columns([2, 3])
        with c1:
            scale_ratio = st.number_input(
                "輸入圖則比例（1 : X）",
                min_value=0.1,
                value=100.0,
                step=5.0,
                format="%.2f",
                help="例如 1:100 輸入 100；1:50 輸入 50；1:75 輸入 75",
            )
        with c2:
            st.info(
                f"目前設定為 **1 : {scale_ratio:g}**\n\n"
                f"換算基準：圖面上每 **1 mm** ＝ 實際 **{(scale_ratio / 1000.0):.4f} m**"
            )
    else:
        c1, c2, c3 = st.columns([2, 2, 2])
        with c1:
            ref_color = st.selectbox("選擇參考線顏色碼", options=unique_colors)
        with c2:
            ref_real_m = st.number_input("參考線實際長度（米 m）", min_value=0.01, value=6.0, step=0.5)
        with c3:
            st.write("")  # 對齊空間
            st.write("")
            exclude_ref_color = st.checkbox("從總計中排除此參考線", value=True)

        ref_df = df_raw[df_raw["顏色碼"] == ref_color]
        ref_count = len(ref_df)
        ref_mm = ref_df["圖面長度(mm)"].sum()

        if ref_count > 1:
            st.warning(f"留意：偵測到 {ref_count} 條 {ref_color} 線，將以其總圖面長度（{ref_mm:.1f} mm）作校準。")

        scale_ratio = (ref_real_m * 1000.0) / ref_mm if ref_mm > 0 else 100.0

    scale_label = f"1 : {scale_ratio:.2f}".rstrip("0").rstrip(".")

    # 計算實際長度
    df_calc = df_raw.copy()
    if exclude_ref_color and ref_color:
        df_calc = df_calc[df_calc["顏色碼"] != ref_color]

    df_calc["計算比例"] = scale_label
    df_calc["實際長度(m)"] = (df_calc["圖面長度(mm)"] * scale_ratio) / 1000.0
    df_calc["實際長度(ft)"] = df_calc["實際長度(m)"] * M_TO_FT

    # 按顏色分組統計
    summary = (
        df_calc.groupby("顏色碼", as_index=False)
        .agg(
            線段數目=("圖面長度(pt)", "count"),
            圖面總長_mm=("圖面長度(mm)", "sum"),
            實際總長_m=("實際長度(m)", "sum"),
            實際總長_ft=("實際長度(ft)", "sum"),
        )
        .sort_values(by="實際總長_m", ascending=False)
        .reset_index(drop=True)
    )
    summary.insert(1, "項目備註（可編輯）", "")
    summary.insert(2, "計算比例", scale_label)

    st.divider()

    # 頂部總覽指標（清楚顯示當前計算比例）
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("當前計算比例", scale_label)
    col2.metric("偵測顏色種類", f"{len(summary)} 種")
    col3.metric("總線段數目", f"{int(summary['線段數目'].sum())} 條")
    col4.metric("全圖總長度", f"{summary['實際總長_m'].sum():.2f} m / {summary['實際總長_ft'].sum():.1f} ft")

    st.divider()

    # 顏色對照色塊
    st.subheader(f"🎨 分色長度總匯（比例 {scale_label}）")
    swatch_html = " ".join(
        [
            f"<span style='display:inline-flex;align-items:center;margin-right:16px;margin-bottom:8px;'>"
            f"<span style='width:18px;height:18px;background:{row['顏色碼']};display:inline-block;"
            f"border:1px solid #999;border-radius:3px;margin-right:6px;'></span>"
            f"<b>{row['顏色碼']}</b>：{row['實際總長_m']:.2f} m（{int(row['線段數目'])} 條）</span>"
            for _, row in summary.iterrows()
        ]
    )
    st.markdown(swatch_html, unsafe_allow_html=True)

    # 可編輯表格
    edited_summary = st.data_editor(
        summary,
        use_container_width=True,
        hide_index=True,
        column_config={
            "顏色碼": st.column_config.TextColumn("顏色碼", disabled=True),
            "計算比例": st.column_config.TextColumn("計算比例", disabled=True),
            "線段數目": st.column_config.NumberColumn("線段數目", disabled=True),
            "圖面總長_mm": st.column_config.NumberColumn("圖面總長 (mm)", format="%.1f", disabled=True),
            "實際總長_m": st.column_config.NumberColumn("實際總長 (m)", format="%.2f", disabled=True),
            "實際總長_ft": st.column_config.NumberColumn("實際總長 (ft)", format="%.2f", disabled=True),
        },
    )

    # 匯出 Excel
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        edited_summary.to_excel(writer, index=False, sheet_name="分色總匯")
        df_calc.to_excel(writer, index=False, sheet_name="逐條明細")

    st.download_button(
        label="📥 下載 Excel 報表 (.xlsx)",
        data=output.getvalue(),
        file_name=f"{uploaded_file.name.rsplit('.', 1)[0]}_度數統計.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    # 分頁明細與圖則預覽
    with st.expander("🔍 查看各頁明細與圖則預覽"):
        tab1, tab2 = st.tabs(["分頁統計", "圖則預覽"])
        with tab1:
            page_summary = (
                df_calc.groupby(["頁數", "顏色碼"], as_index=False)
                .agg(
                    線段數目=("圖面長度(pt)", "count"),
                    實際總長_m=("實際長度(m)", "sum"),
                    實際總長_ft=("實際長度(ft)", "sum"),
                )
            )
            page_summary.insert(2, "計算比例", scale_label)
            st.dataframe(page_summary, use_container_width=True, hide_index=True)

        with tab2:
            preview_page = st.selectbox("選擇預覽頁數", options=selected_pages)
            img_bytes = render_page_image(pdf_bytes, preview_page)
            st.image(img_bytes, caption=f"第 {preview_page} 頁預覽", use_container_width=True)
