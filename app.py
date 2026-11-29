import base64
import io
import math
import re
import fitz  # PyMuPDF
import pandas as pd
import streamlit as st

st.set_page_config(page_title="PDF 分色自動度數及各層進度比較", layout="wide")

PT_TO_MM = 25.4 / 72.0  # 1 PDF point = 0.352777... mm
ALLOWED_TYPES = {"Line", "PolyLine"}
MAX_FILES = 10

# 5 種主要進度顏色（固定排序）
MAIN_COLOR_MAP = {
    "#0255D6": "完成雙邊板",
    "#C243F3": "完成塞棉",
    "#FEB43F": "完成單邊板",
    "#FF4015": "完成起架",
    "#00FFFF": "未完成",
}
MAIN_STAGE_LIST = ["完成雙邊板", "完成塞棉", "完成單邊板", "完成起架", "未完成"]
DASHED_STAGE_LIST = ["完成雙邊板", "完成塞棉", "完成起架", "未完成"]
STAGE_TO_COLOR = {v: k for k, v in MAIN_COLOR_MAP.items()}

# 其它已知顏色備註
EXTRA_COLOR_MAP = {
    "#000000": "改了石膏磚",
    "#FFFFFF": "其它",
    "#FF0000": "其它",
    "#666666": "其它",
}

ALL_KNOWN_COLORS = {**MAIN_COLOR_MAP, **EXTRA_COLOR_MAP}

PRIORITY_ORDER = {
    "完成雙邊板": 1,
    "完成塞棉": 2,
    "完成單邊板": 3,
    "完成起架": 4,
    "未完成": 5,
    "改了石膏磚": 6,
    "其它": 7,
}


def extract_height_from_filename(filename, default_height):
    """從檔名自動讀取高度，例如 1F_4.5m / 2F 3.8M / 3F_4.2米，找不到則回傳預設值"""
    match = re.search(r"(?<![0-9.])(\d+(?:\.\d+)?)\s*(?:m|M|米)(?![a-zA-Z])", filename)
    if match:
        val = float(match.group(1))
        if 0.5 <= val <= 30.0:
            return val, True
    return default_height, False


def make_color_swatch_uri(hex_color, is_dashed=False):
    """產生內嵌於表格的色塊圖片"""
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
    if len(color_tuple) == 1:
        g = color_tuple[0]
        r, g, b = g, g, g
    elif len(color_tuple) == 3:
        r, g, b = color_tuple
    elif len(color_tuple) == 4:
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


def parse_single_pdf(pdf_bytes, floor_name):
    """掃描單份 PDF 內所有頁面的 Line 及 PolyLine 註解（計算所有顏色）"""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    records = []

    for page_idx in range(len(doc)):
        page = doc[page_idx]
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

            border = annot.border or {}
            dashes = border.get("dashes")
            is_dashed = bool(dashes and any(d > 0 for d in dashes))
            line_style = "虛線" if is_dashed else "實線"

            records.append(
                {
                    "樓層": floor_name,
                    "頁數": page_idx + 1,
                    "類型": annot_type,
                    "線條樣式": line_style,
                    "顏色碼": hex_color,
                    "圖面長度(mm)": length_pt * PT_TO_MM,
                }
            )

    doc.close()
    return records


def render_page_image(pdf_bytes, page_num, dpi=150):
    """將指定 PDF 頁面轉為圖片預覽"""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    page = doc[page_num - 1]
    pix = page.get_pixmap(dpi=dpi)
    img_bytes = pix.tobytes("png")
    doc.close()
    return img_bytes


def build_floor_comparison(
    df_style, floor_order, height_map, is_dashed=False, reserved_color=None, reserved_name="未交場", wool_pack_m2=2.88
):
    """
    根據主要顏色建立「各層進度比較表」（實線 5 色、虛線 4 色，並自動計算需棉包數）
    """
    df_main = df_style[df_style["是否主色"]].copy()
    if df_main.empty:
        return pd.DataFrame(), pd.DataFrame(), []

    stage_list = DASHED_STAGE_LIST if is_dashed else MAIN_STAGE_LIST

    pivot_area = (
        df_main.pivot_table(
            index="樓層",
            columns="基礎名稱",
            values="面積(m²)",
            aggfunc="sum",
            fill_value=0.0,
        )
        .reindex(index=floor_order, fill_value=0.0)
        .reindex(columns=stage_list, fill_value=0.0)
    )

    pivot_area = pivot_area[pivot_area.sum(axis=1) > 0]
    if pivot_area.empty:
        return pd.DataFrame(), pd.DataFrame(), []

    pivot_len = (
        df_main.pivot_table(
            index="樓層",
            columns="基礎名稱",
            values="實際長度(m)",
            aggfunc="sum",
            fill_value=0.0,
        )
        .reindex(index=pivot_area.index, fill_value=0.0)
        .reindex(columns=stage_list, fill_value=0.0)
    )

    reserved_len_by_floor = pd.Series(0.0, index=pivot_area.index)
    if reserved_color:
        df_res = df_style[df_style["顏色碼"] == reserved_color]
        if not df_res.empty:
            res_grouped = df_res.groupby("樓層")["實際長度(m)"].sum()
            reserved_len_by_floor = res_grouped.reindex(pivot_area.index, fill_value=0.0)

    prefix = "furring " if is_dashed else ""
    res_col_label = f"{prefix}{reserved_name}"
    display_rows = []
    export_rows = []
    bar_data = []

    def calc_row_metrics(l_double, l_wool, l_single, l_frame, l_unfin, total_len, res_len):
        """套用累計長度與百分比公式（分母統一為該層總長度）"""
        double_len = l_double
        wool_len = l_wool + l_double
        single_len = l_single + l_double
        frame_len = l_frame + l_double
        unfin_len = l_unfin

        def to_pct(val):
            return (val / total_len * 100.0) if total_len > 0 else 0.0

        return {
            "完成雙邊板": (double_len, to_pct(double_len)),
            "完成塞棉": (wool_len, to_pct(wool_len)),
            "完成單邊板": (single_len, to_pct(single_len)),
            "完成起架": (frame_len, to_pct(frame_len)),
            "未完成": (unfin_len, to_pct(unfin_len)),
            "res_pct": to_pct(res_len),
        }

    # 逐層計算
    for floor in pivot_area.index:
        total_area = float(pivot_area.loc[floor].sum())
        total_len = float(pivot_len.loc[floor].sum())
        res_len = float(reserved_len_by_floor.loc[floor])
        h_val = height_map.get(floor, 3.0)

        l_double = float(pivot_len.loc[floor, "完成雙邊板"])
        l_wool = float(pivot_len.loc[floor, "完成塞棉"])
        l_single = float(pivot_len.loc[floor, "完成單邊板"]) if "完成單邊板" in pivot_len.columns else 0.0
        l_frame = float(pivot_len.loc[floor, "完成起架"])
        l_unfin = float(pivot_len.loc[floor, "未完成"])

        m = calc_row_metrics(l_double, l_wool, l_single, l_frame, l_unfin, total_len, res_len)

        # 計算該層需棉面積及包數
        if is_dashed:
            # 虛線：(虛線起架 + 虛線未完成) * 虛線高度 / 每包面積
            wool_need_area = (l_frame + l_unfin) * h_val
        else:
            # 實線：(完成單邊板 + 未完成) * 該層實線高度 / 每包面積
            wool_need_area = (l_single + l_unfin) * h_val
        wool_packs = (wool_need_area / wool_pack_m2) if wool_pack_m2 > 0 else 0.0

        d_row = {
            "樓層": floor,
            "高度 (m)": f"{h_val:.2f}",
            "總長度 (m)": round(total_len, 2),
            "總面積 (m²)": round(total_area, 2),
        }
        e_row = {
            "樓層": floor,
            "高度(m)": round(h_val, 2),
            "總長度(m)": round(total_len, 2),
            "總面積(m²)": round(total_area, 2),
        }

        segments = []
        for stage in stage_list:
            s_len, s_pct = m[stage]
            col_name = f"{prefix}{stage}"
            d_row[col_name] = f"{s_len:.1f} m ({s_pct:.1f}%)"
            e_row[f"{col_name}_長度(m)"] = round(s_len, 2)
            e_row[f"{col_name}_佔比(%)"] = round(s_pct, 1)

            raw_area = float(pivot_area.loc[floor, stage])
            raw_pct = (raw_area / total_area * 100.0) if total_area > 0 else 0.0
            segments.append((stage, STAGE_TO_COLOR[stage], raw_pct, raw_area))

        d_row[f"{res_col_label} (%)"] = f"{res_len:.1f} m ({m['res_pct']:.1f}%)" if reserved_color else "0.0% (未指定色)"
        e_row[f"{res_col_label}_長度(m)"] = round(res_len, 2)
        e_row[f"{res_col_label}_佔總長(%)"] = round(m["res_pct"], 1)

        # 加入需棉數量欄位
        d_row["需棉面積 (m²)"] = round(wool_need_area, 2)
        d_row["需棉數量 (包)"] = f"{wool_packs:.1f} 包 (訂 {math.ceil(wool_packs)} 包)"
        e_row["需棉面積(m²)"] = round(wool_need_area, 2)
        e_row["需棉包數(實計)"] = round(wool_packs, 2)
        e_row["建議訂貨(包)"] = math.ceil(wool_packs)

        display_rows.append(d_row)
        export_rows.append(e_row)
        bar_data.append((floor, total_area, segments))

    # 全盤總計列
    grand_area = float(pivot_area.values.sum())
    grand_len = float(pivot_len.values.sum())
    grand_res_len = float(reserved_len_by_floor.sum())

    g_double = float(pivot_len["完成雙邊板"].sum())
    g_wool = float(pivot_len["完成塞棉"].sum())
    g_single = float(pivot_len["完成單邊板"].sum()) if "完成單邊板" in pivot_len.columns else 0.0
    g_frame = float(pivot_len["完成起架"].sum())
    g_unfin = float(pivot_len["未完成"].sum())

    gm = calc_row_metrics(g_double, g_wool, g_single, g_frame, g_unfin, grand_len, grand_res_len)

    # 全盤總需棉面積（直接加總各層面積，確保每層不同高度時依然精準）
    if is_dashed:
        grand_wool_area = float(pivot_area["完成起架"].sum() + pivot_area["未完成"].sum())
    else:
        grand_wool_area = float(
            (pivot_area["完成單邊板"].sum() if "完成單邊板" in pivot_area.columns else 0.0)
            + pivot_area["未完成"].sum()
        )
    grand_wool_packs = (grand_wool_area / wool_pack_m2) if wool_pack_m2 > 0 else 0.0

    d_total = {
        "樓層": "【全盤總計】",
        "高度 (m)": "-",
        "總長度 (m)": round(grand_len, 2),
        "總面積 (m²)": round(grand_area, 2),
    }
    e_total = {
        "樓層": "【全盤總計】",
        "高度(m)": "-",
        "總長度(m)": round(grand_len, 2),
        "總面積(m²)": round(grand_area, 2),
    }
    total_segments = []
    for stage in stage_list:
        s_len, s_pct = gm[stage]
        col_name = f"{prefix}{stage}"
        d_total[col_name] = f"{s_len:.1f} m ({s_pct:.1f}%)"
        e_total[f"{col_name}_長度(m)"] = round(s_len, 2)
        e_total[f"{col_name}_佔比(%)"] = round(s_pct, 1)

        raw_area = float(pivot_area[stage].sum())
        raw_pct = (raw_area / grand_area * 100.0) if grand_area > 0 else 0.0
        total_segments.append((stage, STAGE_TO_COLOR[stage], raw_pct, raw_area))

    d_total[f"{res_col_label} (%)"] = f"{grand_res_len:.1f} m ({gm['res_pct']:.1f}%)" if reserved_color else "0.0% (未指定色)"
    e_total[f"{res_col_label}_長度(m)"] = round(grand_res_len, 2)
    e_total[f"{res_col_label}_佔總長(%)"] = round(gm["res_pct"], 1)

    d_total["需棉面積 (m²)"] = round(grand_wool_area, 2)
    d_total["需棉數量 (包)"] = f"{grand_wool_packs:.1f} 包 (訂 {math.ceil(grand_wool_packs)} 包)"
    e_total["需棉面積(m²)"] = round(grand_wool_area, 2)
    e_total["需棉包數(實計)"] = round(grand_wool_packs, 2)
    e_total["建議訂貨(包)"] = math.ceil(grand_wool_packs)

    display_rows.append(d_total)
    export_rows.append(e_total)
    bar_data.append(("【全盤總計】", grand_area, total_segments))

    return pd.DataFrame(display_rows), pd.DataFrame(export_rows), bar_data


def render_progress_bars(bar_data, is_dashed=False):
    """用 5 種原色繪製各層堆疊進度條"""
    prefix = "furring " if is_dashed else ""
    legend_html = " ".join(
        [
            f"<span style='display:inline-flex;align-items:center;margin-right:14px;font-size:13px;'>"
            f"<span style='width:14px;height:14px;background:{STAGE_TO_COLOR[s]};display:inline-block;"
            f"border:1px solid #888;border-radius:3px;margin-right:5px;'></span>{prefix}{s}</span>"
            for s in MAIN_STAGE_LIST
        ]
    )
    st.markdown(f"<div style='margin-bottom:10px;'>{legend_html}</div>", unsafe_allow_html=True)

    rows_html = []
    for floor, total_area, segments in bar_data:
        is_total = floor == "【全盤總計】"
        font_weight = "700" if is_total else "500"
        seg_html = ""
        for stage, color, pct, area in segments:
            if pct <= 0:
                continue
            text_color = "#000000" if color in ("#00FFFF", "#FEB43F") else "#FFFFFF"
            label = f"{pct:.0f}%" if pct >= 7 else ""
            seg_html += (
                f"<div title='{prefix}{stage}: {area:.2f} m² ({pct:.1f}%)' "
                f"style='width:{pct:.2f}%;background:{color};color:{text_color};"
                f"font-size:11px;font-weight:600;display:flex;align-items:center;"
                f"justify-content:center;overflow:hidden;white-space:nowrap;'>{label}</div>"
            )
        rows_html.append(
            f"<div style='display:flex;align-items:center;margin-bottom:8px;'>"
            f"<div style='width:140px;font-size:13px;font-weight:{font_weight};padding-right:10px;"
            f"overflow:hidden;text-overflow:ellipsis;white-space:nowrap;'>{floor}</div>"
            f"<div style='flex:1;height:22px;background:#EAECEF;border-radius:4px;overflow:hidden;display:flex;'>"
            f"{seg_html}</div>"
            f"<div style='width:95px;text-align:right;font-size:12px;font-weight:{font_weight};padding-left:8px;'>"
            f"{total_area:.1f} m²</div>"
            f"</div>"
        )
    st.markdown("".join(rows_html), unsafe_allow_html=True)


def render_style_summary(
    df_sub, section_title, is_dashed, scale_label, height_display_text, show_all_colors, editor_key, reserved_color=None, reserved_name="未交場"
):
    """顯示單一線條樣式（實線／虛線）的分色總匯表"""
    st.subheader(section_title)

    if df_sub.empty:
        st.info("此類別暫無偵測到任何線條。")
        return pd.DataFrame()

    summary_all = (
        df_sub.groupby("顏色碼", as_index=False)
        .agg(
            基礎名稱=("基礎名稱", "first"),
            項目名稱=("項目名稱", "first"),
            是否主色=("是否主色", "first"),
            線段數目=("圖面長度(mm)", "count"),
            實際總長_m=("實際長度(m)", "sum"),
            面積_m2=("面積(m²)", "sum"),
        )
    )

    main_mask = summary_all["是否主色"]
    main_total_len = summary_all.loc[main_mask, "實際總長_m"].sum()
    main_total_area = summary_all.loc[main_mask, "面積_m2"].sum()

    def calc_pct(row):
        if row["是否主色"] and main_total_area > 0:
            return (row["面積_m2"] / main_total_area) * 100.0
        if reserved_color and row["顏色碼"] == reserved_color and main_total_len > 0:
            return (row["實際總長_m"] / main_total_len) * 100.0
        return None

    summary_all["佔總數(%)"] = summary_all.apply(calc_pct, axis=1)

    def get_sort_weight(row):
        if row["基礎名稱"] in PRIORITY_ORDER:
            return PRIORITY_ORDER[row["基礎名稱"]]
        if reserved_color and row["顏色碼"] == reserved_color:
            return 5.5
        return 99

    summary_all["_排序權重"] = summary_all.apply(get_sort_weight, axis=1)
    summary_all = (
        summary_all.sort_values(by=["_排序權重", "面積_m2"], ascending=[True, False])
        .drop(columns=["_排序權重", "基礎名稱"])
        .reset_index(drop=True)
    )

    if show_all_colors:
        display_df = summary_all.copy()
    else:
        keep_mask = summary_all["是否主色"] | (summary_all["顏色碼"] == reserved_color if reserved_color else False)
        display_df = summary_all[keep_mask].copy()

    hidden_count = len(summary_all) - len(display_df)

    m1, m2, m3, m4 = st.columns(4)
    label_prefix = "Furring（虛線）" if is_dashed else "實線"
    m1.metric(f"{label_prefix}高度", height_display_text)
    m2.metric(f"{label_prefix}5色總長度", f"{main_total_len:.2f} m")
    m3.metric(f"{label_prefix}5色總面積", f"{main_total_area:.2f} m²")

    if reserved_color:
        res_len = summary_all.loc[summary_all["顏色碼"] == reserved_color, "實際總長_m"].sum()
        res_pct = (res_len / main_total_len * 100.0) if main_total_len > 0 else 0.0
        m4.metric(f"{reserved_name}佔總長", f"{res_pct:.1f}% ({res_len:.1f} m)")
    else:
        m4.metric(f"{reserved_name}佔總長", "未指定顏色")

    if hidden_count > 0:
        st.caption(f"💡 已隱藏 {hidden_count} 種非主要顏色（如要查看，請在上方勾選「顯示所有顏色」）。")

    if display_df.empty:
        st.info("暫無 5 種主要顏色的線條。")
    else:
        display_df.insert(0, "顏色", display_df["顏色碼"].map(lambda c: make_color_swatch_uri(c, is_dashed=is_dashed)))
        display_cols = ["顏色", "項目名稱", "線段數目", "實際總長_m", "面積_m2", "佔總數(%)", "顏色碼"]
        st.data_editor(
            display_df[display_cols],
            use_container_width=True,
            hide_index=True,
            key=editor_key,
            column_config={
                "顏色": st.column_config.ImageColumn("顏色", width="small"),
                "項目名稱": st.column_config.TextColumn("項目名稱（可編輯）"),
                "線段數目": st.column_config.NumberColumn("線段數目", disabled=True),
                "實際總長_m": st.column_config.NumberColumn("實際總長 (m)", format="%.2f", disabled=True),
                "面積_m2": st.column_config.NumberColumn("面積 (m²)", format="%.2f", disabled=True),
                "佔總數(%)": st.column_config.NumberColumn("佔5色總數 (%)", format="%.1f%%", disabled=True),
                "顏色碼": st.column_config.TextColumn("顏色碼", disabled=True),
            },
        )

    export_df = summary_all.drop(columns=["是否主色"]).copy()
    export_df.insert(1, "計算比例", scale_label)
    export_df.insert(2, "高度說明", height_display_text)
    export_df = export_df.rename(
        columns={
            "實際總長_m": "實際總長(m)",
            "面積_m2": "面積(m²)",
        }
    )
    return export_df


# ================= 主介面 =================
st.title("📏 PDF 分色自動度數及各層進度比較")
st.caption("支援一次上載最多 10 個 PDF 檔案，自動從檔名讀取每層實線高度（如 1F_4.5m.pdf），並可在表格隨時微調。")

uploaded_files = st.file_uploader(
    f"上載 PDF 檔案（每次最多 {MAX_FILES} 個）",
    type=["pdf"],
    accept_multiple_files=True,
)

if uploaded_files:
    if len(uploaded_files) > MAX_FILES:
        st.warning(f"每次最多支援 {MAX_FILES} 個檔案，已自動取用前 {MAX_FILES} 個檔案進行計算。")
        uploaded_files = uploaded_files[:MAX_FILES]

    all_records = []
    file_bytes_map = {}
    floor_order = []

    for f in uploaded_files:
        floor_name = f.name.rsplit(".", 1)[0]
        if floor_name in file_bytes_map:
            floor_name = f"{floor_name}_{len(floor_order) + 1}"
        f_bytes = f.getvalue()
        file_bytes_map[floor_name] = f_bytes
        floor_order.append(floor_name)
        all_records.extend(parse_single_pdf(f_bytes, floor_name))

    if not all_records:
        st.warning(
            "在所有上載的 PDF 中都找不到任何 Line 或 PolyLine 註解。\n\n"
            "請確認在 PDF Expert 儲存時沒有選擇「合併副本 (Flatten)」。"
        )
        st.stop()

    df_calc = pd.DataFrame(all_records)
    detected_extra_colors = sorted([c for c in df_calc["顏色碼"].unique() if c not in MAIN_COLOR_MAP])

    # ================= 全盤參數設定 =================
    st.subheader("📐 全盤參數設定")
    c1, c2, c3, c4 = st.columns([2, 2, 2, 2])
    with c1:
        scale_ratio = st.number_input(
            "圖則比例（1 : X）",
            min_value=0.1,
            value=100.0,
            step=5.0,
            format="%.2f",
        )
    with c2:
        default_solid_height = st.number_input(
            "預設實線高度（米 m）",
            min_value=0.01,
            value=3.00,
            step=0.10,
            format="%.2f",
            help="檔名沒有寫高度時自動套用此高度",
        )
    with c3:
        furring_height = st.number_input(
            "虛線 Furring 統一高度（米 m）",
            min_value=0.01,
            value=3.00,
            step=0.10,
            format="%.2f",
        )
    with c4:
        st.write("")
        st.write("")
        show_all_colors = st.checkbox("顯示所有顏色（含其它顏色）", value=False)

    # 預留項目設定（例如：未交場）
    r1, r2 = st.columns([2, 3])
    with r1:
        reserved_name = st.text_input("📌 預留報表項目名稱", value="未交場").strip() or "未交場"
    with r2:
        color_options = ["暫未指定"] + detected_extra_colors
        selected_res_color = st.selectbox(
            f"選擇代表「{reserved_name}」的顏色（計算：該顏色長度 ÷ 整層5色總長度）",
            options=color_options,
            format_func=lambda c: c if c == "暫未指定" else f"{c} ({EXTRA_COLOR_MAP.get(c, '自訂顏色')})",
        )
    reserved_color = None if selected_res_color == "暫未指定" else selected_res_color
    # 棉規格設定（實線 / 虛線）
    w1, w2, w3 = st.columns([2, 2, 2])
    with w1:
        solid_wool_type = st.selectbox(
            "🧶 實線棉規格",
            ["600x75棉 (2.88 m²/包)", "400x75棉 (1.92 m²/包)", "自訂"],
        )
    with w2:
        if solid_wool_type == "600x75棉 (2.88 m²/包)":
            solid_wool_m2 = 2.88
            st.number_input("實線每包面積 (m²)", value=2.88, disabled=True, format="%.2f")
        elif solid_wool_type == "400x75棉 (1.92 m²/包)":
            solid_wool_m2 = 1.92
            st.number_input("實線每包面積 (m²)", value=1.92, disabled=True, format="%.2f")
        else:
            solid_wool_m2 = st.number_input("實線每包面積 (m²)", min_value=0.01, value=2.88, step=0.01, format="%.2f")
    with w3:
        furring_wool_m2 = st.number_input(
            "🧶 虛線 600x50棉 每包面積 (m²)",
            min_value=0.01,
            value=4.32,
            step=0.01,
            format="%.2f",
        )

    # ================= 各層實線高度設定表（方案 1 + 2） =================
    with st.expander("🏢 各層實線高度設定（自動讀取檔名，可直接點擊修改）", expanded=True):
        st.caption("💡 貼士：檔名寫上高度（如 `1F_4.5m.pdf`、`2F 3.8M.pdf`）會自動帶入；亦可在下表直接修改個別樓層高度。")
        init_height_rows = []
        for fl in floor_order:
            h_val, matched = extract_height_from_filename(fl, default_solid_height)
            init_height_rows.append(
                {
                    "樓層": fl,
                    "來源": "檔名自動讀取" if matched else "套用預設值",
                    "實線高度 (m)": h_val,
                }
            )
        height_df = pd.DataFrame(init_height_rows)
        edited_height_df = st.data_editor(
            height_df,
            use_container_width=True,
            hide_index=True,
            key="floor_height_editor",
            column_config={
                "樓層": st.column_config.TextColumn("樓層（檔案名稱）", disabled=True),
                "來源": st.column_config.TextColumn("高度來源", disabled=True),
                "實線高度 (m)": st.column_config.NumberColumn(
                    "實線高度 (m)（可編輯）",
                    min_value=0.01,
                    max_value=50.0,
                    step=0.10,
                    format="%.2f",
                ),
            },
        )

    solid_height_map = dict(zip(edited_height_df["樓層"], edited_height_df["實線高度 (m)"]))
    furring_height_map = {fl: furring_height for fl in floor_order}
    scale_label = f"1 : {scale_ratio:.2f}".rstrip("0").rstrip(".")

    # 計算所有數值
    df_calc["是否主色"] = df_calc["顏色碼"].isin(MAIN_COLOR_MAP.keys())

    def resolve_base_name(hex_c):
        if hex_c in MAIN_COLOR_MAP:
            return MAIN_COLOR_MAP[hex_c]
        if reserved_color and hex_c == reserved_color:
            return reserved_name
        return EXTRA_COLOR_MAP.get(hex_c, "未定義")

    df_calc["基礎名稱"] = df_calc["顏色碼"].map(resolve_base_name)
    df_calc["項目名稱"] = df_calc.apply(
        lambda r: f"furring {r['基礎名稱']}" if r["線條樣式"] == "虛線" else r["基礎名稱"],
        axis=1,
    )
    df_calc["計算比例"] = scale_label
    df_calc["高度(m)"] = df_calc.apply(
        lambda r: furring_height if r["線條樣式"] == "虛線" else solid_height_map.get(r["樓層"], default_solid_height),
        axis=1,
    )
    df_calc["實際長度(m)"] = (df_calc["圖面長度(mm)"] * scale_ratio) / 1000.0
    df_calc["面積(m²)"] = df_calc["實際長度(m)"] * df_calc["高度(m)"]

    df_solid = df_calc[df_calc["線條樣式"] == "實線"].copy()
    df_dashed = df_calc[df_calc["線條樣式"] == "虛線"].copy()

    # 預先計算各層進度比較表
    solid_comp_disp, solid_comp_exp, solid_bars = build_floor_comparison(
        df_solid, floor_order, solid_height_map, is_dashed=False, reserved_color=reserved_color, reserved_name=reserved_name,wool_pack_m2=solid_wool_m2
    )
    dashed_comp_disp, dashed_comp_exp, dashed_bars = build_floor_comparison(
        df_dashed, floor_order, furring_height_map, is_dashed=True, reserved_color=reserved_color, reserved_name=reserved_name,wool_pack_m2   =furring_wool_m2
    )

    st.divider()

    # ================= 3 個主要分頁 =================
    tab_compare, tab_total, tab_single = st.tabs(
        ["📊 各層進度比較（5色 + 預留項）", "📈 全盤分色總匯", "📄 單層明細及預覽"]
    )

    with tab_compare:
        st.subheader(f"➖ 實線：各層進度比較（比例 {scale_label} ｜ 各層獨立高度）")
        if solid_comp_disp.empty:
            st.info("各層暫無實線的 5 種主要顏色資料。")
        else:
            render_progress_bars(solid_bars, is_dashed=False)
            st.dataframe(solid_comp_disp, use_container_width=True, hide_index=True)

        st.divider()

        st.subheader(f"┄ 虛線 Furring：各層進度比較（比例 {scale_label} ｜ 統一高度 {furring_height:.2f} m）")
        if dashed_comp_disp.empty:
            st.info("各層暫無虛線（Furring）的 5 種主要顏色資料。")
        else:
            render_progress_bars(dashed_bars, is_dashed=True)
            st.dataframe(dashed_comp_disp, use_container_width=True, hide_index=True)

    with tab_total:
        unique_solid_h = sorted(set(round(v, 2) for v in solid_height_map.values()))
        solid_h_text = f"{unique_solid_h[0]:.2f} m" if len(unique_solid_h) == 1 else f"{unique_solid_h[0]:.2f}~{unique_solid_h[-1]:.2f} m"

        export_solid = render_style_summary(
            df_sub=df_solid,
            section_title=f"➖ 全盤實線分色統計（共 {len(uploaded_files)} 個檔案）",
            is_dashed=False,
            scale_label=scale_label,
            height_display_text=solid_h_text,
            show_all_colors=show_all_colors,
            editor_key="total_solid_editor",
            reserved_color=reserved_color,
            reserved_name=reserved_name,
        )
        st.divider()
        export_dashed = render_style_summary(
            df_sub=df_dashed,
            section_title=f"┄ 全盤虛線 Furring 分色統計（共 {len(uploaded_files)} 個檔案）",
            is_dashed=True,
            scale_label=scale_label,
            height_display_text=f"{furring_height:.2f} m",
            show_all_colors=show_all_colors,
            editor_key="total_dashed_editor",
            reserved_color=reserved_color,
            reserved_name=reserved_name,
        )

    with tab_single:
        selected_floor = st.selectbox("選擇要檢視的樓層（檔案）", options=floor_order)
        df_floor = df_calc[df_calc["樓層"] == selected_floor]
        df_floor_solid = df_floor[df_floor["線條樣式"] == "實線"]
        df_floor_dashed = df_floor[df_floor["線條樣式"] == "虛線"]
        fl_solid_h = solid_height_map.get(selected_floor, default_solid_height)

        render_style_summary(
            df_sub=df_floor_solid,
            section_title=f"➖ {selected_floor} － 實線統計",
            is_dashed=False,
            scale_label=scale_label,
            height_display_text=f"{fl_solid_h:.2f} m",
            show_all_colors=show_all_colors,
            editor_key=f"single_solid_{selected_floor}",
            reserved_color=reserved_color,
            reserved_name=reserved_name,
        )
        st.divider()
        render_style_summary(
            df_sub=df_floor_dashed,
            section_title=f"┄ {selected_floor} － 虛線 Furring 統計",
            is_dashed=True,
            scale_label=scale_label,
            height_display_text=f"{furring_height:.2f} m",
            show_all_colors=show_all_colors,
            editor_key=f"single_dashed_{selected_floor}",
            reserved_color=reserved_color,
            reserved_name=reserved_name,
        )

        with st.expander(f"🖼️ 預覽 {selected_floor} 圖則"):
            f_bytes = file_bytes_map[selected_floor]
            doc_tmp = fitz.open(stream=f_bytes, filetype="pdf")
            num_pages = len(doc_tmp)
            doc_tmp.close()
            p_num = st.selectbox("選擇頁數", options=list(range(1, num_pages + 1)), key="preview_page_sel")
            st.image(render_page_image(f_bytes, p_num), caption=f"{selected_floor} - 第 {p_num} 頁", use_container_width=True)

    st.divider()

    # ================= 匯出完整 Excel 報表 =================
    export_detail = df_calc[
        ["樓層", "頁數", "類型", "線條樣式", "顏色碼", "項目名稱", "計算比例", "高度(m)", "實際長度(m)", "面積(m²)"]
    ]

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        if not solid_comp_exp.empty:
            solid_comp_exp.to_excel(writer, index=False, sheet_name="各層進度比較_實線")
        if not dashed_comp_exp.empty:
            dashed_comp_exp.to_excel(writer, index=False, sheet_name="各層進度比較_Furring")
        if not export_solid.empty:
            export_solid.to_excel(writer, index=False, sheet_name="全盤實線總匯_全色")
        if not export_dashed.empty:
            export_dashed.to_excel(writer, index=False, sheet_name="全盤Furring總匯_全色")
        export_detail.to_excel(writer, index=False, sheet_name="逐條明細")

    st.download_button(
        label="📥 下載各層進度比較及全盤統計 Excel (.xlsx)",
        data=output.getvalue(),
        file_name="各層進度比較_度數統計.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )