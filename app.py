import io
import math
import fitz  # PyMuPDF
import pandas as pd
import streamlit as st

st.set_page_config(page_title="PDF 分色自動度數工具", layout="wide")

PT_TO_MM = 25.4 / 72.0  # 1 PDF point = 0.352777... mm
M_TO_FT = 3.2808399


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


def calc_polyline_length(points, closed=False):
    """計算一系列點位的總長度 (pt)"""
    if not points or len(points) < 2:
        return 0.0
    total = 0.0
    for i in range(len(points) - 1):
        x1, y1 = points[i][0], points[i][1]
        x2, y2 = points[i + 1][0], points[i + 1][1]
        total += math.hypot(x2 - x1, y2 - y1)
    if closed and len(points) >= 3:
        x1, y1 = points[-1][0], points[-1][1]
        x2, y2 = points[0][0], points[0][1]
        total += math.hypot(x2 - x1, y2 - y1)
    return total


def extract_annot_length_pt(annot, allowed_types):
    """根據註解類型計算單個標註的長度 (pt)"""
    annot_type = annot.type[1]  # 例如 'Line', 'PolyLine', 'Polygon', 'Ink', 'Square'
    if annot_type not in allowed_types:
        return None

    if annot_type == "Square":
        rect = annot.rect
        return 2.0 * (rect.width + rect.height)

    verts = annot.vertices
    if not verts:
        return 0.0

    # Ink (手繪筆) 通常是嵌套列表: [[(x,y), ...], [(x,y), ...]]
    if annot_type == "Ink":
        if isinstance(verts[0], (list, tuple)) and len(verts[0]) > 0 and isinstance(verts[0][0], (list, tuple)):
            return sum(calc_polyline_length(stroke, closed=False) for stroke in verts)
        return calc_polyline_length(verts, closed=False)

    # Line / PolyLine / Polygon
    is_closed = annot_type == "Polygon"
    return calc_polyline_length(verts, closed=is_closed)


def parse_pdf_annotations(pdf_bytes, selected_pages, allowed_types):
    """掃描指定頁面的所有註解線條"""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    records = []

    for page_num in selected_pages:
        page = doc[page_num - 1]
        annots = page.annots()
        if not annots:
            continue

        for annot in annots:
            length_pt = extract_annot_length_pt(annot, allowed_types)
            if length_pt is None or length_pt <= 0:
                continue

            colors = annot.colors or {}
            stroke_color = colors.get("stroke") or colors.get("fill")
            hex_color = rgb_to_hex(stroke_color)

            records.append(
                {
                    "頁數": page_num,
                    "類型": annot.type[1],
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
st.title("📏 PDF Expert 自動分色計長度")
st.caption("上載在 PDF Expert 畫好線的 PDF（切記不要按「合併副本 / Flatten」），自動按顏色加總長度。")

uploaded_file = st.file_uploader("上載 PDF 檔案", type=["pdf"])

if uploaded_file is not None:
    pdf_bytes = uploaded_file.getvalue()
    doc_info = fitz.open(stream=pdf_bytes, filetype="pdf")
    total_pages = len(doc_info)
    doc_info.close()

    # 側邊欄設定
    with st.sidebar:
        st.header("⚙️ 計算設定")

        # 1. 選擇頁數
        all_pages = list(range(1, total_pages + 1))
        selected_pages = st.multiselect(
            "選擇要計算的頁數",
            options=all_pages,
            default=all_pages,
        )

        # 2. 選擇要計算的筆觸類型
        st.subheader("包含的繪圖工具")
        inc_line = st.checkbox("直線 / 箭嘴 (Line)", value=True)
        inc_polyline = st.checkbox("折線 (PolyLine)", value=True)
        inc_ink = st.checkbox("手繪筆 (Ink)", value=True)
        inc_polygon = st.checkbox("多邊形周界 (Polygon)", value=False)
        inc_square = st.checkbox("矩形周界 (Square)", value=False)

        allowed_types = []
        if inc_line:
            allowed_types.append("Line")
        if inc_polyline:
            allowed_types.append("PolyLine")
        if inc_ink:
            allowed_types.append("Ink")
        if inc_polygon:
            allowed_types.append("Polygon")
        if inc_square:
            allowed_types.append("Square")

        st.divider()

        # 3. 比例尺模式
        st.subheader("比例尺設定")
        scale_mode = st.radio(
            "換算方式",
            ["直接輸入圖則比例 (如 1:100)", "指定參考線顏色自動校準"],
        )

        scale_ratio = 100.0
        if scale_mode == "直接輸入圖則比例 (如 1:100)":
            preset = st.selectbox(
                "常用比例",
                ["1:50", "1:100", "1:150", "1:200", "1:500", "自訂"],
                index=1,
            )
            if preset == "自訂":
                scale_ratio = st.number_input("輸入比例分母 (1 : X)", min_value=1.0, value=100.0, step=10.0)
            else:
                scale_ratio = float(preset.split(":")[1])

    if not selected_pages:
        st.warning("請在左側選擇最少一頁進行計算。")
        st.stop()

    # 解析 PDF 註解
    df_raw = parse_pdf_annotations(pdf_bytes, selected_pages, allowed_types)

    if df_raw.empty:
        st.warning(
            "在所選頁面中找不到任何線條註解。\n\n"
            "常見原因：\n"
            "1. 在 PDF Expert 儲存時誤選了「合併副本 (Flatten)」，令線條與底圖融為一體。\n"
            "2. 左側未勾選對應的繪圖工具類型。"
        )
        st.stop()

    # 處理「參考線顏色校準」邏輯
    unique_colors = sorted(df_raw["顏色碼"].unique().tolist())
    exclude_ref_color = False
    ref_color = None

    if scale_mode == "指定參考線顏色自動校準":
        with st.sidebar:
            ref_color = st.selectbox("選擇參考線的顏色碼", options=unique_colors)
            ref_real_m = st.number_input("該參考線的實際長度（米 m）", min_value=0.01, value=6.0, step=0.5)
            exclude_ref_color = st.checkbox("從總計中排除此參考線", value=True)

            ref_df = df_raw[df_raw["顏色碼"] == ref_color]
            ref_count = len(ref_df)
            ref_mm = ref_df["圖面長度(mm)"].sum()

            if ref_count > 1:
                st.info(f"留意：偵測到 {ref_count} 條 {ref_color} 線，將以其總圖面長度作校準。")

            # 反推等效比例：實際(mm) / 圖面(mm)
            scale_ratio = (ref_real_m * 1000.0) / ref_mm if ref_mm > 0 else 100.0
            st.success(f"自動推算等效比例：約 **1 : {scale_ratio:.1f}**")

    # 計算實際長度
    df_calc = df_raw.copy()
    if exclude_ref_color and ref_color:
        df_calc = df_calc[df_calc["顏色碼"] != ref_color]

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

    # 加入「項目名稱」空白欄供用戶填寫
    summary.insert(1, "項目備註（可編輯）", "")

    # 頂部總覽指標
    col1, col2, col3 = st.columns(3)
    col1.metric("偵測顏色種類", f"{len(summary)} 種")
    col2.metric("總線段數目", f"{int(summary['線段數目'].sum())} 條")
    col3.metric("全圖總長度", f"{summary['實際總長_m'].sum():.2f} m / {summary['實際總長_ft'].sum():.1f} ft")

    st.divider()

    # 顯示顏色對照色塊
    st.subheader("🎨 分色長度總匯")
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

    # 可編輯表格（讓用戶即時填寫每種顏色代表什麼工程項目）
    edited_summary = st.data_editor(
        summary,
        use_container_width=True,
        hide_index=True,
        column_config={
            "顏色碼": st.column_config.TextColumn("顏色碼", disabled=True),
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

    # 分頁與圖則預覽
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
            st.dataframe(page_summary, use_container_width=True, hide_index=True)

        with tab2:
            preview_page = st.selectbox("選擇預覽頁數", options=selected_pages)
            img_bytes = render_page_image(pdf_bytes, preview_page)
            st.image(img_bytes, caption=f"第 {preview_page} 頁預覽", use_container_width=True)
