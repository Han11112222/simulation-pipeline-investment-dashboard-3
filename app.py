import streamlit as st
import pandas as pd
import numpy as np
import numpy_financial as npf
import math

# [설정] 페이지 기본
st.set_page_config(page_title="신규배관 경제성 분석 Simulation ver3", layout="wide")

# --------------------------------------------------------------------------
# [설정] 개정 기준값(디폴트) 및 수정용 비밀번호
# --------------------------------------------------------------------------
EDIT_PASSWORD = "1234"
DEFAULTS = {
    "rate_pct": 5.86,      # 할인율 (IRR, %)
    "c_maint": 8337,       # m당 연간 배관유지비 (원)
    "c_adm_jeon": 17357,   # 전당 연간 일반관리비 (원)
    "c_adm_m": 11870,      # m당 연간 판매관리비 (원)
}

# 개별난방용 시뮬레이션 기본값 — 전수만 입력하면 아래 값이 자동 적용됨
INDIV_DEFAULT_METER_GRADE = 4        # 계량기 등급 (보통 4등급)

# 용도별 전당 월 사용량 [MJ/월] — 가정용 (2026.8.1 기준, 2026.8.5 수정, 2026.8.18 이후 신규투자분 적용)
# 주택 유형 → {세부 용도: 월 사용량}  (취사용 = '취사 단독', 개별난방용 = '난방 겸용')
HOUSING_TYPES = ["공동주택", "단독주택", "원룸"]
USAGE_MJ_PER_MONTH = {
    "공동주택": {"취사용": 179.0, "개별난방용": 2093.0},
    "단독주택": {"취사용": 221.0, "개별난방용": 2255.0},
    "원룸":     {"취사용": 191.0, "개별난방용": 1548.0},
}

# 기준열량 (MJ/㎥): 도시가스협회 공문 기준 42.48 (10,145 kcal × 4.1868 / 1,000), 2022.7.1 ~ 2027.6.30 적용 — 사내 엑셀과 동일
HEAT_MJ_PER_M3 = 42.48

# 투자 판정 기준: IRR이 할인율보다 이만큼(%p) 이상 높으면 '강력추천' (조정 가능)
STRONG_IRR_SPREAD_PCT = 2.0

# 세션 상태 초기화 (최초 1회만 디폴트값 세팅)
for _k, _v in DEFAULTS.items():
    if _k not in st.session_state:
        st.session_state[_k] = _v
# 용도별 전당 월 사용량 표: 화면 맨 아래 표에서 수정하면 위 판매량 기본값에 반영 (세션 동안 유지)
USAGE_COLS = {"취사용": "취사 단독 (MJ/월)", "개별난방용": "난방 겸용 (MJ/월)"}


def _usage_default_df():
    return pd.DataFrame({
        "주택 유형": HOUSING_TYPES,
        USAGE_COLS["취사용"]: [USAGE_MJ_PER_MONTH[h]["취사용"] for h in HOUSING_TYPES],
        USAGE_COLS["개별난방용"]: [USAGE_MJ_PER_MONTH[h]["개별난방용"] for h in HOUSING_TYPES],
    })


if "usage_df" not in st.session_state:
    st.session_state.usage_df = _usage_default_df()
if "usage_reset_n" not in st.session_state:
    st.session_state.usage_reset_n = 0


def usage_mj(housing, gas_type):
    """주택 유형·세부 용도의 전당 월 사용량(MJ/월). 표에 없으면 None"""
    col = USAGE_COLS.get(gas_type)
    if col is None or housing is None:
        return None
    row = st.session_state.usage_df[st.session_state.usage_df["주택 유형"] == housing]
    if row.empty or pd.isna(row[col].iloc[0]):
        return None
    return float(row[col].iloc[0])


if "edit_unlocked" not in st.session_state:
    st.session_state.edit_unlocked = False
if "pw_error" not in st.session_state:
    st.session_state.pw_error = False
if "pw_input" not in st.session_state:
    st.session_state.pw_input = ""
if "reset_n" not in st.session_state:
    st.session_state.reset_n = 0  # 잠글 때마다 증가 -> 키 없는 입력칸도 기본값으로 원복


def try_unlock():
    if st.session_state.pw_input == EDIT_PASSWORD:
        st.session_state.edit_unlocked = True
        st.session_state.pw_error = False
    else:
        st.session_state.pw_error = True
    st.session_state.pw_input = ""


def do_lock():
    # 다시 잠글 때 개정 기준값으로 원복
    st.session_state.edit_unlocked = False
    st.session_state.pw_error = False
    st.session_state.reset_n += 1
    for k, v in DEFAULTS.items():
        st.session_state[k] = v


# [함수] 천단위 콤마 입력칸 (st.number_input은 콤마 표시를 지원하지 않아 텍스트 입력으로 대체)
#  - 소수점 없이 정수로 표시·입력, 입력 후 Enter/포커스 이동 시 자동으로 1,234,567 형태로 정리
#  - value(기본값)가 바뀌면(예: 공급 전수 변경) 입력칸도 새 기본값으로 갱신
def _fmt_comma(v):
    return f"{int(round(v)):,}"


def _parse_num(txt):
    try:
        return float(str(txt).replace(",", "").replace(" ", "").strip())
    except Exception:
        return None


def _supports_localized_number_format() -> bool:
    try:
        major, minor = (int(x) for x in st.__version__.split(".")[:2])
        return (major, minor) >= (1, 45)
    except Exception:
        return False


def show_wide_table(styled_df, df, label_cols=("구분",), px=115, label_px=210):
    """연도별 표: 숫자(예: 261,304,451)가 잘리지 않도록 열 너비를 넉넉히 고정 (넘치면 가로 스크롤).
       구버전 Streamlit(픽셀 너비/고정열 미지원)이면 'medium' 너비로 대체"""
    def _cfg(num_w, lab_w, pin):
        cfg = {}
        for c in df.columns:
            if c in label_cols:
                cfg[c] = st.column_config.Column(c, width=lab_w, pinned=True) if pin else st.column_config.Column(c, width=lab_w)
            else:
                cfg[c] = st.column_config.Column(c, width=num_w)
        return cfg
    for num_w, lab_w, pin in ((px, label_px, True), (px, label_px, False), ("medium", "medium", False)):
        try:
            st.dataframe(styled_df, use_container_width=True, hide_index=True, column_config=_cfg(num_w, lab_w, pin))
            return
        except Exception:
            continue
    st.dataframe(styled_df, use_container_width=True, hide_index=True)


def comma_input(label, value, key, min_value=0):
    default = int(round(float(value)))
    sig_k, val_k = key + "__def", key + "__val"
    if key not in st.session_state or st.session_state.get(sig_k) != default:
        st.session_state[sig_k] = default
        st.session_state[val_k] = default
        st.session_state[key] = _fmt_comma(default)

    def _cb():
        v = _parse_num(st.session_state[key])
        if v is None or (min_value is not None and v < min_value):
            v = st.session_state[val_k]          # 잘못된 입력은 직전 값으로 복원
        v = int(round(v))
        st.session_state[val_k] = v
        st.session_state[key] = _fmt_comma(v)

    st.text_input(label, key=key, on_change=_cb)
    return st.session_state[val_k]


# [함수] 금융 계산 로직
def manual_npv(rate, values):
    return sum(v / ((1 + rate) ** i) for i, v in enumerate(values))

def calculate_simulation(sim_len, sim_inv, sim_contrib, sim_other, sim_vol, sim_rev, sim_cost, 
                         sim_jeon, sim_basic_rev, rate, tax, dep_period, analysis_period, c_maint, c_adm_jeon, c_adm_m,
                         sales_price_mj, purchase_price_mj):
    
    # 1. 초기 순투자액 (Year 0)
    net_inv = sim_inv - sim_contrib - sim_other
    
    # 2. 고정 수익/비용 항목 계산
    margin_total = (sim_rev - sim_cost) + sim_basic_rev 
    unit_margin = (sim_rev - sim_cost) / sim_vol if sim_vol > 0 else (sales_price_mj - purchase_price_mj)
    
    cost_sga = (sim_len * c_maint) + (sim_len * c_adm_m) + (sim_jeon * c_adm_jeon)
    annual_depreciation = sim_inv / dep_period if dep_period > 0 else 0
    
    # 3. 세후 현금흐름(OCF) 산출
    flows = [-net_inv]
    ocfs = []
    
    for year in range(1, int(analysis_period) + 1):
        current_dep = annual_depreciation if year <= dep_period else 0
        current_ebit = margin_total - cost_sga - current_dep
        current_ni = math.trunc(current_ebit * (1 - tax))   # 엑셀 ROUNDDOWN(세전이익×(1−세율), 0)과 동일
        current_ocf = current_ni + current_dep
        
        flows.append(current_ocf)
        ocfs.append(current_ocf)

    first_ocf = ocfs[0] if len(ocfs) > 0 else 0
    first_ebit = margin_total - cost_sga - annual_depreciation
    
    # 좀비 배관(가짜 흑자) 판별 및 민감도 분석 로직
    ocf_with_dep = (margin_total - cost_sga - annual_depreciation) * (1 - tax) + annual_depreciation
    ocf_without_dep = (margin_total - cost_sga) * (1 - tax)
    is_zombie = (ocf_with_dep > 0) and (ocf_without_dep < 0)
    
    if cost_sga > 0:
        zombie_threshold_pct = (margin_total / cost_sga - 1) * 100
    else:
        zombie_threshold_pct = float('inf')
    
    # 4. 지표 산출
    npv_val = manual_npv(rate, flows)
    
    npv_30_val = manual_npv(rate, flows[:31]) if len(flows) >= 31 else npv_val
    
    irr_val = None
    irr_reason = ""
    
    if net_inv <= 0:
        irr_reason = "초기 순투자비가 0원 이하(보조금/분담금 과다)로 수익률 산출 의미 없음"
    elif all(f <= 0 for f in ocfs): 
        irr_reason = "운영 적자 지속(모든 연도 OCF ≤ 0)으로 투자금 회수 불가"
    else:
        try:
            irr_val = npf.irr(flows)
        except:
            irr_reason = "계산 오류 발생 (현금흐름 부호 변동 없음 등)"
    
    # 5. 감가상각 종료를 완벽히 반영한 목표 판매량 역산 함수
    unit_margin_for_req = sales_price_mj - purchase_price_mj
    
    def get_req_vol(target_period):
        pvifa_total = (1 - (1 + rate) ** (-target_period)) / rate if rate != 0 else target_period
        pvifa_dep = (1 - (1 + rate) ** (-min(target_period, dep_period))) / rate if rate != 0 else min(target_period, dep_period)
        
        if pvifa_total > 0 and (1 - tax) > 0:
            target_margin_minus_sga = (net_inv - annual_depreciation * tax * pvifa_dep) / (pvifa_total * (1 - tax))
            target_margin = target_margin_minus_sga + cost_sga
            
            req_v = (target_margin - sim_basic_rev) / unit_margin_for_req if unit_margin_for_req > 0 else 0
            return math.ceil(max(0, req_v))
        return 0

    required_vol_30 = get_req_vol(30)
    required_vol_50 = get_req_vol(50)
    
    return {
        "npv": npv_val, "npv_30": npv_30_val, "irr": irr_val, "irr_reason": irr_reason, "net_inv": net_inv, 
        "first_ocf": first_ocf, "first_ebit": first_ebit, "sga": cost_sga, 
        "dep": annual_depreciation, "margin": margin_total, "flows": flows, 
        "required_vol_30": required_vol_30, "required_vol_50": required_vol_50,
        "avg_ocf": np.mean(ocfs), "is_zombie": is_zombie,
        "zombie_threshold_pct": zombie_threshold_pct
    }

# --------------------------------------------------------------------------
# [데이터] 상품별 요금 단가표 (2026.8.1 기준)
# --------------------------------------------------------------------------
gas_rates = {
    "취사용": {"sales": 23.7742, "purchase": 20.8495, "is_residential": True},
    "개별난방용": {"sales": 23.7742, "purchase": 20.8495, "is_residential": True},
    "중앙난방용(중집용)": {"sales": 23.7343, "purchase": 20.8495, "is_residential": True},
    "영업용1(영업용)": {"sales": 22.9672, "purchase": 19.0904, "is_residential": False},
    "영업용2(목욕탕 등)": {"sales": 22.9672, "purchase": 19.0904, "is_residential": False},
    "업무난방용": {"sales": 29.4511, "purchase": 25.5743, "is_residential": False},
    "냉난방공조용(하절기외)": {"sales": 27.5615, "purchase": 23.6847, "is_residential": False},
    "냉난방공조용(하절기)": {"sales": 19.0525, "purchase": 16.5964, "is_residential": False},
    "산업용": {"sales": 24.9694, "purchase": 23.5305, "is_residential": False},
    "연료전지": {"sales": 23.0407, "purchase": 22.0808, "is_residential": False},
    "열병합": {"sales": 26.3997, "purchase": 23.5149, "is_residential": False},
    "열전용설비(주택용 외)": {"sales": 29.2176, "purchase": 26.3327, "is_residential": False},
    "수송용": {"sales": 28.6304, "purchase": 22.9926, "is_residential": False}
}

# --------------------------------------------------------------------------
# [UI] 메인 화면 최상단 (가스 용도 선택)
# --------------------------------------------------------------------------
st.title("🏗️ 신규배관 경제성 분석 Simulation ver3")

col_title, col_toggle = st.columns([0.7, 0.3])
with col_title:
    st.subheader("📌 가스 용도 및 요금 선택")
    st.markdown("분석할 가스 용도 그룹을 먼저 선택하신 후, 하단에서 세부 용도를 선택해 주세요.")
with col_toggle:
    st.markdown("<br>", unsafe_allow_html=True) # 줄맞춤을 위한 빈 공간
    net_zero_mode = st.toggle("🌱 Net Zero 기준 (2050년, 24년 분석)", value=False)

group_sel = st.radio("■ 용도 그룹", ["가정용", "일반용", "기타", "복합용도"], horizontal=True)
housing_type = None

if group_sel == "가정용":
    selected_gas_type = st.selectbox("↳ 세부 용도 선택", ["취사용", "개별난방용", "중앙난방용(중집용)"], index=1)
    is_residential = gas_rates[selected_gas_type]["is_residential"]
    housing_type = st.selectbox("↳ 주택 유형 선택 (용도별 전당 월 사용량 표 기준)", HOUSING_TYPES)
elif group_sel == "일반용":
    selected_gas_type = st.selectbox("↳ 세부 용도 선택", ["영업용1(영업용)", "영업용2(목욕탕 등)", "업무난방용", "냉난방공조용(하절기외)", "냉난방공조용(하절기)"])
    is_residential = gas_rates[selected_gas_type]["is_residential"]
elif group_sel == "기타":
    selected_gas_type = st.selectbox("↳ 세부 용도 선택", ["산업용", "연료전지", "열병합", "열전용설비(주택용 외)", "수송용"])
    is_residential = gas_rates[selected_gas_type]["is_residential"]
else:
    selected_gas_type = "복합용도 (수기입력)"
    is_residential = st.checkbox("↳ 주택용 세대 기본요금 포함 여부 (체크 시 하단에 기본요금 활성화)", value=False)

# 가정용 > 개별난방용: 계량기 4등급·전당 판매량 기본값을 적용하는 케이스
is_indiv_heating = (group_sel == "가정용" and selected_gas_type == "개별난방용")

st.markdown("---")

# --------------------------------------------------------------------------
# [UI] 좌측 사이드바
# --------------------------------------------------------------------------
with st.sidebar:
    st.header("⚙️ 분석 변수")

    # ---- 기준값 수정 잠금/해제 ----
    if st.session_state.edit_unlocked:
        st.success("🔓 기준값 수정 모드 (잠금 시 개정 기준값으로 원복)")
        st.button("🔒 잠금 및 기준값 원복", on_click=do_lock, use_container_width=True)
    else:
        st.info("🔒 개정 기준값이 적용되어 있습니다. 수정하려면 비밀번호를 입력하세요.")
        st.text_input("비밀번호", type="password", key="pw_input", on_change=try_unlock)
        st.button("🔑 수정 잠금 해제", on_click=try_unlock, use_container_width=True)
        if st.session_state.pw_error:
            st.error("❌ 비밀번호가 올바르지 않습니다.")

    locked = not st.session_state.edit_unlocked

    # ---- 전당 사용량 별도 입력 (단순 시뮬레이션용 · 비밀번호 불필요) ----
    st.subheader("🏠 전당 사용량 (시뮬레이션)")
    sim_unit = st.radio("입력 단위", ["MJ/월", "㎥/월"], horizontal=True, key="sim_usage_unit")
    sim_usage_input = st.number_input(f"전당 월 사용량 ({sim_unit})", min_value=0.0, value=0.0, step=1.0,
                                      format="%.1f", key=f"sim_usage_{sim_unit}")
    # 0이면 미적용(기존 기준값 사용)
    sim_usage_mj = sim_usage_input if sim_unit == "MJ/월" else sim_usage_input * HEAT_MJ_PER_M3
    if sim_usage_mj > 0:
        st.caption(f"✅ 적용 중: 전당 월 **{sim_usage_mj:,.0f} MJ** (≈ {sim_usage_mj / HEAT_MJ_PER_M3:,.1f} ㎥)  \n"
                   "연간 판매량 = 공급 전수 × 입력값 × 12개월")
    else:
        st.caption("0이면 적용하지 않고 기존 기준값을 사용합니다.")
    st.markdown("---")

    st.subheader("📊 분석 기준")
    rate_pct = st.number_input("할인율 (%)", step=0.01, format="%.2f", key="rate_pct", disabled=locked)
    tax_pct = st.number_input("법인세율+주민세율 (%)", value=22.0, step=0.1, format="%.1f",
                              key=f"tax_pct_{st.session_state.reset_n}", disabled=locked)
    
    # Net Zero 토글 활성화 시 기본값 24년으로 세팅 및 잠금 (일반 모드에서는 비밀번호 해제 시에만 수정 가능)
    default_period = 24 if net_zero_mode else 30
    dep_period = st.number_input("감가상각 연수 (년)", value=default_period, step=1,
                                 key=f"dep_{net_zero_mode}_{st.session_state.reset_n}",
                                 disabled=(net_zero_mode or locked))
    analysis_period = st.number_input("경제성 분석 연수 (년)", value=default_period, step=1,
                                      key=f"ana_{net_zero_mode}_{st.session_state.reset_n}",
                                      disabled=(net_zero_mode or locked))
    
    st.subheader("💰 비용 단가 (개정 기준값)")
    c_maint = st.number_input("m당 연간 배관유지비 (원/m)", format="%d", step=1, key="c_maint", disabled=locked)
    c_adm_jeon = st.number_input("전당 연간 일반관리비 (원/전)", format="%d", step=1, key="c_adm_jeon", disabled=locked)
    c_adm_m = st.number_input("m당 연간 판매관리비 (원/m)", format="%d", step=1, key="c_adm_m", disabled=locked)
    
    RATE = rate_pct / 100
    TAX = tax_pct / 100
    
    st.markdown("---")
    st.header("📋 상품별 요금 (단가 확인 및 수정)")
    
    if group_sel == "복합용도":
        st.info("💡 **복합용도**는 메인 화면 우측 '수익 정보' 탭에서 연간 판매액과 판매원가 총액을 직접 수기 입력합니다.")
        sales_price_mj = 0.0
        purchase_price_mj = 0.0
    else:
        sales_price_mj = st.number_input("MJ당 판매가격 (원)", value=gas_rates[selected_gas_type]["sales"], format="%.4f")
        purchase_price_mj = st.number_input("MJ당 사입가격 (원)", value=gas_rates[selected_gas_type]["purchase"], format="%.4f")
        st.caption(f"💡 현재 설정된 단위 판매수익(판매가 − 사입가): **{sales_price_mj - purchase_price_mj:.4f} 원/MJ**")

# --------------------------------------------------------------------------
# [UI] 메인 화면 데이터 입력 및 분석
# --------------------------------------------------------------------------
col1, col2 = st.columns(2)
REQUIRED_KEYS = ["in_len", "in_inv", "in_jeon", "in_grade", "in_contrib"]   # 필수 입력 항목 (배경색 표시)
REQUIRED_BG = "#FFF2B3"
_req_css = ", ".join(f".st-key-{k} div[data-baseweb='input'], .st-key-{k} input" for k in REQUIRED_KEYS)

with col1:
    st.markdown(f"<style>{_req_css} {{ background-color: {REQUIRED_BG} !important; }}</style>", unsafe_allow_html=True)
    st.subheader("1. 투자 정보")
    st.caption(f"🟨 노란색 배경 = 필수 입력 항목 (기타 이익은 선택 입력)")
    sim_len = comma_input("투자 길이 (m)", 0, "in_len")
    sim_inv = comma_input("총 공사비 (원)", 0, "in_inv")
    
    sim_jeon = comma_input("공급 전수 (전)", 0, "in_jeon")

    use_manual_contrib = st.toggle("🔄 시설 분담금 수기 입력", value=False)
    
    if not use_manual_contrib:
        default_grade = float(INDIV_DEFAULT_METER_GRADE) if is_indiv_heating else 0.0
        meter_grade_input = comma_input("계량기 등급 입력", default_grade, "in_grade")
        if is_indiv_heating:
            st.caption(f"ℹ️ 개별난방용 기본 계량기 등급: **{INDIV_DEFAULT_METER_GRADE}등급** (필요 시 수정 가능)")
        # 주택용(전수 기준): 시설 분담금 = 공급 전수 × 계량기 등급 × 22,730원 / 그 외 용도: 등급 × 22,730원
        contrib_units = sim_jeon if is_residential else 1
        sim_contrib = int(contrib_units * meter_grade_input * 22730)
        if is_residential:
            st.info(f"계산된 시설 분담금: **{sim_contrib:,.0f} 원** ({sim_jeon:,}전 × {meter_grade_input:,.0f}등급 × 22,730원)")
        else:
            st.info(f"계산된 시설 분담금: **{sim_contrib:,.0f} 원** (등급 × 22,730원)")
        current_meter_grade = meter_grade_input
    else:
        sim_contrib = comma_input("시설 분담금 (원)", 0, "in_contrib")
        current_meter_grade = sim_contrib / 22730 if sim_contrib > 0 else 0.0
        
    sim_other = comma_input("기타 이익 (보조금, 원) ※ 당사 지원 시 −금액 입력", 0, "in_other", min_value=None)
    
    st.markdown("---")
    use_meter_estimator = st.toggle("💡 최소 계량기 등급 추정", value=False)
    
    op_hours = 0
    if use_meter_estimator:
        st.markdown("**[최소 계량기 추정기 및 판매량 연동]**")
        est_product = st.selectbox("상품 선택", ["난방", "냉난방", "일반"])
        est_usage = st.selectbox("용도 및 업종", ["업무빌딩", "교육시설", "판매시설", "의료기관", "종교시설", "목욕시설", "숙박시설", "영업용"])
        
        op_hours_data = {
            "난방": {"업무빌딩": 240, "교육시설": 222, "판매시설": 298, "의료기관": 543, "종교시설": 230, "목욕시설": 659, "숙박시설": 721, "영업용": 582},
            "냉난방": {"업무빌딩": 520, "교육시설": 523, "판매시설": 536, "의료기관": 960, "종교시설": 390, "목욕시설": 659, "숙박시설": 721, "영업용": 582},
            "일반": {"업무빌딩": 411, "교육시설": 335, "판매시설": 441, "의료기관": 500, "종교시설": 136, "목욕시설": 659, "숙박시설": 721, "영업용": 582}
        }
        op_hours = op_hours_data[est_product][est_usage]
        st.caption(f"ℹ️ 참고 연간 가동시간: **{op_hours} 시간**")
        
        if current_meter_grade > 0 and sim_usage_mj <= 0:
            st.success(f"👉 **우측 '연간 판매량'에 예상치({current_meter_grade:,.0f}등급 × {op_hours:,}시간)가 자동 기입되었습니다.**")
            
        meter_est_placeholder = st.empty()

with col2:
    st.subheader("2. 수익 정보 (연간)")
    
    use_m3 = st.toggle("🔄 단위 환산 (㎥ 입력 활성화)", value=True)
    
    # 기본 판매량은 MJ를 기준값으로 보관 (㎥로 바꿨다가 되돌릴 때 생기는 반올림 오차 방지 → 사내 엑셀과 동일한 값)
    if sim_usage_mj > 0:
        # 좌측 '전당 사용량(시뮬레이션)' 입력이 있으면 최우선 적용
        default_vol_mj_exact = float(int(sim_jeon * sim_usage_mj * 12 + 1e-6))
        st.warning(f"🧪 시뮬레이션 적용 중: 전당 월 {sim_usage_mj:,.0f} MJ × 12개월 × {sim_jeon:,}전 "
                   f"= **{default_vol_mj_exact:,.0f} MJ** (≈ {int(default_vol_mj_exact / HEAT_MJ_PER_M3):,} ㎥)")
        if sim_jeon <= 0:
            st.caption("⚠️ '공급 전수'를 입력해야 판매량이 계산됩니다.")
        if use_meter_estimator:
            st.caption("ℹ️ 계량기 추정 판매량 대신 좌측 입력값을 사용합니다.")
    elif use_meter_estimator:
        default_vol_mj_exact = float(current_meter_grade * op_hours) * HEAT_MJ_PER_M3
    elif group_sel == "가정용" and usage_mj(housing_type, selected_gas_type) is not None:
        # 가정용: 공급 전수 × 전당 월 사용량(MJ) × 12개월 (전수·주택유형을 바꾸면 기본값도 자동 갱신)
        _mj_month = usage_mj(housing_type, selected_gas_type)
        default_vol_mj_exact = float(int(sim_jeon * _mj_month * 12))
        st.caption(f"ℹ️ 기본 판매량: {housing_type} {selected_gas_type} 전당 월 {_mj_month:,.0f} MJ × 12개월 × {sim_jeon:,}전 "
                   f"= **{default_vol_mj_exact:,.0f} MJ** (≈ {int(default_vol_mj_exact / HEAT_MJ_PER_M3):,} ㎥, 수정 가능)")
    else:
        default_vol_mj_exact = 0.0
    default_vol_m3 = int(default_vol_mj_exact / HEAT_MJ_PER_M3)      # 엑셀 INT(MJ ÷ 열량)와 동일하게 내림
    default_vol_mj = int(round(default_vol_mj_exact))

    if use_m3:
        input_vol = comma_input("연간 판매량 (㎥) - ⭐️제언된 목표량을 입력해보세요", default_vol_m3, "in_vol_m3")
        # 기본값 그대로면 정확한 MJ 사용, 직접 고친 경우에만 ㎥ × 열량으로 환산
        sim_vol = default_vol_mj_exact if input_vol == default_vol_m3 else input_vol * HEAT_MJ_PER_M3
        st.caption(f"ℹ️ 환산 열량: **{sim_vol:,.0f} MJ** (적용 열량: {HEAT_MJ_PER_M3:g} MJ/㎥)")
    else:
        input_mj = comma_input("연간 판매량 (MJ) - ⭐️제언된 목표량을 입력해보세요", default_vol_mj, "in_vol_mj")
        sim_vol = default_vol_mj_exact if input_mj == default_vol_mj else input_mj
        st.caption(f"ℹ️ 환산 부피: **{int(sim_vol / HEAT_MJ_PER_M3):,} ㎥** (적용 열량: {HEAT_MJ_PER_M3:g} MJ/㎥)")
    
    if group_sel == "복합용도":
        st.markdown("👉 **[복합용도] 가스 연간 판매액 및 판매원가 직접 입력**")
        sim_rev = comma_input("가스 연간 판매액 (원) 입력", 0, "in_rev")
        sim_cost = comma_input("가스 연간 판매원가 (원) 입력", 0, "in_cost")
        
        if sim_vol > 0:
            effective_sales_price = sim_rev / sim_vol
            effective_purchase_price = sim_cost / sim_vol
        else:
            effective_sales_price = 0.0
            effective_purchase_price = 0.0
    else:
        sim_rev = int(sim_vol * sales_price_mj)
        sim_cost = int(sim_vol * purchase_price_mj)
        # 세 줄의 시작 위치를 맞추기 위해 아이콘 칸 너비를 고정한 안내 박스로 표시
        _row = lambda ic, nm, v: (f"<div style='display:flex;align-items:center;'>"
                                  f"<span style='display:inline-block;width:2.2em;'>{ic}</span>"
                                  f"<span><b>{nm}:</b> {v:,.0f} 원</span></div>")
        st.markdown(
            "<div style='background:rgba(28,131,225,0.1);color:rgb(0,66,128);border-radius:0.5rem;"
            "padding:1rem 1rem;line-height:2.1;'>"
            + _row("💰", "가스 연간 판매액", sim_rev)
            + _row("💸", "가스 연간 판매원가", sim_cost)
            + _row("📈", "가스판매 수익", sim_rev - sim_cost)
            + "</div>", unsafe_allow_html=True)
        effective_sales_price = sales_price_mj
        effective_purchase_price = purchase_price_mj

    profit_slot = st.empty()   # 연간 손익 요약 자리 (기본요금 수익이 정해진 뒤 아래에서 채움)
    
    st.markdown("---")
    
    if is_residential:
        st.markdown(f"**🏡 주택용 성격({selected_gas_type}) - 기본요금 적용 중**")
        sim_basic_price = comma_input("월 기본요금 단가 (원/전/월)", 900, "in_basic")
        sim_basic_rev = sim_basic_price * sim_jeon * 12
        st.info(f"계산된 연간 기본요금 수익: **{sim_basic_rev:,.0f} 원**")
    else:
        st.markdown(f"**🏢 기타 용도({selected_gas_type}) - 기본요금 미적용**")
        sim_basic_rev = 0
        st.info("해당 용도는 세대별 기본요금이 합산되지 않습니다.")

    # ── 연간 손익 요약: 매출 − 원가 = 매출이익 → (+기본요금수익 − 판관비) = 영업이익(간이) ──
    _gas_profit = sim_rev - sim_cost                                              # 매출이익 (가스판매수익)
    _sga_pipe = sim_len * c_maint                                                 # 배관유지비
    _sga_adm = sim_len * c_adm_m + sim_jeon * c_adm_jeon                          # 일반관리비(판매관리비)
    _op_profit = _gas_profit + sim_basic_rev - _sga_pipe - _sga_adm               # 영업이익 (감가상각 전)
    _dep_year = sim_inv / dep_period if dep_period > 0 else 0                     # 연 감가상각비
    with profit_slot.container():
        st.markdown("##### 📊 연간 손익 요약 (간이)")
        _rows = [
            ("**매출이익 (가스판매수익)**", _gas_profit),
            ("(+) 기본요금수익", sim_basic_rev),
            ("(−) 판관비 (배관유지비 + 일반관리비)", -(_sga_pipe + _sga_adm)),
        ]
        _md = "| 구분 | 금액 (원) |\n|:--|--:|\n" + "\n".join(f"| {n} | {v:,.0f} |" for n, v in _rows)
        st.markdown(_md)
        if _op_profit >= 0:
            st.success(f"**영업이익 (감가상각 전): {_op_profit:,.0f} 원**")
        else:
            st.error(f"**영업이익 (감가상각 전): {_op_profit:,.0f} 원**")
        st.caption(f"※ 감가상각비({_dep_year:,.0f}원/년)까지 차감한 세전이익은 {_op_profit - _dep_year:,.0f}원 "
                   "(사내 엑셀의 '세전 수요개발 기대이익'). 세금·할인율은 반영하지 않은 단순 연간 수치입니다.")

if "run_sim" not in st.session_state:
    st.session_state.run_sim = False

if st.button("🚀 경제성 분석 실행", type="primary"):
    st.session_state.run_sim = True

if st.session_state.run_sim:
    if ((sim_rev - sim_cost) + sim_basic_rev) < 0:
        st.warning("⚠️ 수익 정보(연간 총수익 = 가스판매수익 + 기본요금수익)를 확인해 주세요. (0 이상이어야 분석 가능합니다)")
    else:
        result_top_container = st.container()
        toggle_container = st.container()
        chart_container = st.container()
        
        with toggle_container:
            long_term_mode = st.toggle("📈 장기분석 (최대 50년) 활성화", value=False)
            
        active_period = 50 if long_term_mode else analysis_period
        
        res = calculate_simulation(sim_len, sim_inv, sim_contrib, sim_other, sim_vol, sim_rev, sim_cost, 
                                   sim_jeon, sim_basic_rev, RATE, TAX, dep_period, active_period, c_maint, c_adm_jeon, c_adm_m,
                                   effective_sales_price, effective_purchase_price)
        
        # 절대 손익분기점(Break-Even) 등급을 역산하는 무한 시뮬레이션 엔진
        if use_meter_estimator and op_hours > 0:
            exact_grade = 0
            for g in range(1, 10001):  # 1등급부터 10000등급까지 가상 테스트
                test_contrib = int(g * 22730 * (sim_jeon if is_residential else 1))
                test_vol_m3 = float(g * op_hours)
                test_vol_mj = test_vol_m3 * HEAT_MJ_PER_M3
                test_rev = int(test_vol_mj * effective_sales_price)
                test_cost = int(test_vol_mj * effective_purchase_price)
                
                test_res = calculate_simulation(sim_len, sim_inv, test_contrib, sim_other, test_vol_mj, test_rev, test_cost, 
                                                sim_jeon, sim_basic_rev, RATE, TAX, dep_period, 30, c_maint, c_adm_jeon, c_adm_m,
                                                effective_sales_price, effective_purchase_price)
                
                # NPV가 0이 넘는 흑자 전환점을 찾는 순간 스톱!
                if test_res['npv_30'] >= 0:
                    exact_grade = g
                    break
            
            if exact_grade > 0:
                meter_est_placeholder.success(f"✨ 30년 경제성 만족 절대 최소 계량기: **{exact_grade} 등급** 이상 필요")
            else:
                meter_est_placeholder.error("✨ 30년 경제성 만족 최소 계량기: 산출 불가 (초기 공사비 과대 또는 수익 부족)")
            
        with result_top_container:
            st.divider()

            # ── 투자 판정 배너 (강력추천 / 추천 / 보류필요) ──
            #  · 보류 필요 : 30년 기준 NPV < 0
            #  · 투자 추천 : 30년 기준 NPV ≥ 0 (단, 수익률 여유가 작거나 50년 기준 부족·좀비 배관 위험이 있으면 주의 표시)
            #  · 강력 추천 : 30년 NPV ≥ 0 이고 IRR이 할인율보다 STRONG_IRR_SPREAD_PCT(%p) 이상 높으며,
            #                50년 장기 기준 충족·좀비 배관 아님 (초기 순투자 ≤ 0 이라 IRR 계산이 불가한 경우는 IRR 조건 생략)
            _npv30 = res['npv_30']
            _ok30 = _npv30 >= 0
            _ok50 = sim_vol >= res['required_vol_50']
            _irr_txt = f" · IRR {res['irr'] * 100:.2f}%" if res['irr'] is not None else ""
            _irr_strong = (res['irr'] is None) or (res['irr'] * 100 >= rate_pct + STRONG_IRR_SPREAD_PCT)
            if _ok30 and _ok50 and _irr_strong and not res['is_zombie']:
                _v_title, _v_icon, _v_fg, _v_bg = "투자 강력추천", "🌟", "#0B6E2E", "#DFF5E6"
                _v_msg = f"30년 NPV {_npv30:,.0f}원{_irr_txt} (할인율 {rate_pct:.2f}% 대비 여유 충분) · 50년 장기 기준도 충족"
            elif _ok30:
                _notes = []
                if res['is_zombie']:
                    _notes.append("좀비 배관 위험(감가상각 종료 후 운영 적자)")
                if not _ok50:
                    _notes.append("50년 장기 기준 부족")
                if not _irr_strong:
                    _notes.append(f"수익률 여유 작음(할인율 {rate_pct:.2f}% 대비 +{STRONG_IRR_SPREAD_PCT:g}%p 미만)")
                _v_title, _v_icon, _v_fg, _v_bg = "투자추천", "👍", "#0B4F9C", "#E1EEFC"
                _v_msg = f"30년 기준 경제성 충족 · 30년 NPV {_npv30:,.0f}원{_irr_txt}" + (" · 주의: " + ", ".join(_notes) if _notes else "")
            else:
                _v_title, _v_icon, _v_fg, _v_bg = "투자 보류필요", "⛔", "#B3261E", "#FDE7E5"
                _v_msg = f"30년 기준 NPV {_npv30:,.0f}원 (적자) · 판매량·투자비 등 조건 재검토 필요"
            st.markdown(
                f"<div style='background:{_v_bg};border:2px solid {_v_fg};border-radius:14px;padding:18px 24px;margin:6px 0 14px 0;'>"
                f"<div style='font-size:34px;font-weight:800;color:{_v_fg};line-height:1.3;'>{_v_icon} {_v_title}</div>"
                f"<div style='font-size:16px;color:{_v_fg};margin-top:4px;'>{_v_msg}</div></div>",
                unsafe_allow_html=True)
            st.caption(f"※ 판정 기준: 30년 NPV < 0 → 보류필요 / 30년 NPV ≥ 0 → 추천 / 추가로 IRR이 할인율보다 {STRONG_IRR_SPREAD_PCT:g}%p 이상 높고 50년 기준 충족·좀비 배관 아님 → 강력추천")
            
            if res['is_zombie']:
                st.error("🧟‍♂️ **[주의] 좀비 배관 (가짜 흑자 구간) 감지!**\n\n초기 30년(감가상각 기간) 동안은 세금 혜택으로 인해 장부상 흑자를 띄지만, **감가상각이 종료되는 31년 차부터는 방패가 사라져 순수 운영 적자(마이너스)로 수직 낙하**하여 미래 세대에 엄청난 비용 부담을 주는 배관입니다. 아래 차트 위 **'장기분석 토글'**을 켜서 꺾이는 지점을 직접 확인해 보세요!")
                
            m1, m2, m3 = st.columns(3)
            m1.metric(f"순현재가치 (NPV) - {active_period}년 누적", f"{res['npv']:,.0f} 원")
            
            if res['irr'] is None:
                m2.metric("내부수익률 (IRR)", "계산 불가")
                st.error(f"🚩 **불가 사유**: {res['irr_reason']}")
            else:
                m2.metric("내부수익률 (IRR)", f"{res['irr']*100:.2f} %")
            
            dpp_msg = "회수 가능" if res['npv'] > 0 else "회수 불가 (분석기간 내)"
            m3.metric("할인회수기간 (DPP)", dpp_msg)
            
            if long_term_mode and active_period > 30:
                if res['npv_30'] >= 0:
                    st.caption(f"💡 참고: 초기 30년 시점까지 끊어서 본 NPV는 **{res['npv_30']:,.0f} 원**으로 경제성을 만족(흑자)했습니다.")
                else:
                    st.caption(f"💡 참고: 초기 30년 시점까지 끊어서 본 NPV도 **{res['npv_30']:,.0f} 원**으로 적자 상태입니다.")

            st.subheader("🧐 NPV 산출 사유 분석 (사내 엑셀 기준)")
            st.markdown(f"""
            현재 {active_period}년 누적 NPV가 **{res['npv']:,.0f}원**으로 산출된 주요 구조는 다음과 같습니다:
            1. **운영 수익성**: 연간 총수익 {res['margin']:,.0f}원  
               (= 가스판매수익 {sim_rev - sim_cost:,.0f}원 + 기본요금수익 {sim_basic_rev:,.0f}원)에서 판관비 합계 {res['sga']:,.0f}원(배관유지비 + 일반관리비)을 차감
            2. **고정비 부담**: 매년 **{res['dep']:,.0f}원**의 감가상각비 발생 (최대 {dep_period}년)
            3. **현금흐름**: 초기(감가상각 기간)에는 **{res['first_ocf']:,.0f}원**의 세후 현금흐름 발생
            4. **미래 가치 누적**: 총 **{active_period}년** 간의 현금흐름이 할인율 {rate_pct}%로 할인되어 반영됨
            """)

            st.divider()
            
            st.subheader("📉 좀비 배관 민감도 분석 (유지/관리비 인상 리스크)")
            if res['is_zombie']:
                st.error("🚨 이미 감가상각 종료 후 운영 적자가 발생하는 **좀비 배관** 상태입니다.")
            elif res['margin'] <= 0:
                st.error("🚨 연간 총수익(가스판매수익 + 기본요금수익) 자체가 0 이하인 구조적 적자 상태입니다.")
            elif res['zombie_threshold_pct'] == float('inf'):
                st.success("✅ 유지관리비가 0원으로 설정되어 있어 좀비 배관 전락 위험이 없습니다.")
            else:
                st.warning(f"⚠️ 현재 설정된 판관비(유지비+관리비)가 향후 **약 {res['zombie_threshold_pct']:,.1f}% 이상 상승**하면, 감가상각 종료 후 적자로 전환되는 **좀비 배관**이 됩니다.")
                st.info(f"👉 **수익 방어선:** 연간 총수익({res['margin']:,.0f}원) = 판관비 합계({res['sga']:,.0f}원) + 잉여 수익({res['margin'] - res['sga']:,.0f}원)")
                
            st.divider()
            
            st.subheader("💡 경제성 확보를 위한 제언")
            
            req_vol_m3_30 = res['required_vol_30'] / HEAT_MJ_PER_M3
            req_vol_m3_50 = res['required_vol_50'] / HEAT_MJ_PER_M3
            sim_vol_m3 = sim_vol / HEAT_MJ_PER_M3
            
            is_30_ok = sim_vol >= res['required_vol_30']
            is_50_ok = sim_vol >= res['required_vol_50']
            
            if is_30_ok and is_50_ok:
                st.success(f"✅ 현재 판매량은 30년 및 50년 장기 기준 모두 경제성 확보 기준(목표 IRR {rate_pct}%)을 충족합니다.")
            elif is_30_ok and not is_50_ok:
                st.warning(f"⚠️ 현재 판매량은 **기본 30년 기준으로는 경제성을 만족**하나, **50년 장기 기준으로는 부족**합니다. (감가상각 종료 후 적자 누적)")
            elif not is_30_ok and is_50_ok:
                st.warning(f"⚠️ 현재 판매량은 30년 기준으로는 부족하나, 50년 장기 기준으로는 경제성을 만족합니다.")
            else:
                st.error(f"⚠️ 현재 분석 조건으로는 30년 및 50년 기준 모두 경제성이 부족합니다. (목표 IRR {rate_pct}%)")
                
            col_m1, col_m2, col_m3 = st.columns(3)
            with col_m1:
                st.markdown("👉 **현재 입력 판매량**")
                if is_30_ok:
                    st.success(f"### **{sim_vol_m3:,.0f} ㎥**\n\n≙ **{sim_vol:,.0f} MJ**")
                else:
                    st.error(f"### **{sim_vol_m3:,.0f} ㎥**\n\n≙ **{sim_vol:,.0f} MJ**")
            with col_m2:
                st.markdown("👉 **[최소 기준] 30년 경제성 만족**")
                st.info(f"### **{req_vol_m3_30:,.0f} ㎥**\n\n≙ **{res['required_vol_30']:,.0f} MJ**")
            with col_m3:
                st.markdown("👉 **[안정 기준] 50년 경제성 만족**")
                st.success(f"### **{req_vol_m3_50:,.0f} ㎥**\n\n≙ **{res['required_vol_50']:,.0f} MJ**")

            # ── 간신히 경제성(30년 NPV ≥ 0)을 넘는 공급 전수 / 공사비 (다른 입력은 그대로 두고 하나씩만 변경) ──
            def _npv_for(n_jeon=None, inv=None):
                jeon, contrib, basic = sim_jeon, sim_contrib, sim_basic_rev
                vol, rev, cost = sim_vol, sim_rev, sim_cost
                if n_jeon is not None:                       # 전수를 바꾸면 전당 판매량·기본요금·분담금이 같은 비율로 변한다고 가정
                    f = n_jeon / sim_jeon
                    jeon = n_jeon
                    vol, rev, cost = sim_vol * f, int(sim_rev * f), int(sim_cost * f)
                    basic = sim_basic_rev * f
                    contrib = int(n_jeon * meter_grade_input * 22730) if not use_manual_contrib else sim_contrib * f
                r_ = calculate_simulation(sim_len, sim_inv if inv is None else inv, contrib, sim_other, vol, rev, cost,
                                          jeon, basic, RATE, TAX, dep_period, analysis_period, c_maint, c_adm_jeon, c_adm_m,
                                          effective_sales_price, effective_purchase_price)
                return r_['npv_30']

            def _krw(x):                                     # 123,400,000 → '1억 2,340만 원'
                x = int(x)
                eok, man = x // 100_000_000, (x % 100_000_000) // 10_000
                parts = ([f"{eok:,}억"] if eok else []) + ([f"{man:,}만"] if man else [])
                return (" ".join(parts) if parts else "0") + " 원"

            st.markdown("#### 🎯 간신히 경제성(30년 NPV ≥ 0)을 넘는 조건 (약)")
            be1, be2 = st.columns(2)
            with be1:
                st.markdown("👉 **최소 공급 전수 (약)**")
                if not is_residential or sim_jeon <= 0:
                    st.info("공급 전수가 판매량·분담금에 직접 연동되는 주택용에서, 전수를 입력하면 표시됩니다.")
                else:
                    _cap = 1_000_000
                    _n1, _ncap = _npv_for(n_jeon=1), _npv_for(n_jeon=_cap)
                    if _ncap <= _n1 or _ncap < 0:
                        st.error("전수를 늘려도 NPV가 0 이상이 되지 않습니다. (전당 수익이 전당 비용보다 작음)")
                    else:
                        if _n1 >= 0:
                            _n_min = 1
                        else:
                            _lo, _hi = 1, _cap                # _npv_for(_lo) < 0 <= _npv_for(_hi)
                            while _hi - _lo > 1:
                                _mid = (_lo + _hi) // 2
                                if _npv_for(n_jeon=_mid) >= 0:
                                    _hi = _mid
                                else:
                                    _lo = _mid
                            _n_min = _hi
                        _gap = sim_jeon - _n_min
                        st.info(f"### **약 {_n_min:,} 전 이상**\n\n현재 {sim_jeon:,}전 ({'여유' if _gap >= 0 else '부족'} {abs(_gap):,}전)")
            with be2:
                st.markdown("👉 **최대 공사비 (약)**")
                if _npv_for(inv=0) < 0:
                    st.error("공사비가 0원이어도 NPV가 0 미만입니다. (수익 부족)")
                else:
                    _lo, _hi = 0.0, float(max(sim_inv, 1_000_000))
                    while _npv_for(inv=_hi) >= 0 and _hi < 1e13:
                        _lo, _hi = _hi, _hi * 2
                    for _ in range(60):
                        _mid = (_lo + _hi) / 2
                        if _npv_for(inv=_mid) >= 0:
                            _lo = _mid
                        else:
                            _hi = _mid
                    _inv_max = int(_lo // 1_000_000 * 1_000_000)          # 100만 원 단위로 내림(보수적)
                    _gap = _inv_max - sim_inv
                    st.info(f"### **약 {_krw(_inv_max)} 이하**\n\n현재 {sim_inv:,}원 ({'여유' if _gap >= 0 else '초과'} {_krw(abs(_gap))})")
            st.caption("※ 다른 입력값은 그대로 두고 전수 또는 공사비 하나만 바꿨을 때 30년 NPV가 0이 되는 경계값입니다. "
                       "전수는 전당 판매량·기본요금·시설 분담금이 현재와 같은 비율로 늘어난다고 가정했고, 공사비는 100만 원 단위로 내림했습니다.")
        
        with chart_container:
            chart_data = pd.DataFrame({
                "Year": range(0, int(active_period) + 1),
                "Cumulative Cash Flow": np.cumsum(res['flows'])
            })
            st.line_chart(chart_data, x="Year", y="Cumulative Cash Flow")

            with st.expander("📊 [세부 분석] 연도별 손익 계산 및 NPV/IRR 상세 내역 보기"):
                
                years = [str(i) for i in range(1, int(active_period) + 1)]
                
                val_sales = sim_rev
                val_cogs = sim_cost
                val_margin = sim_rev - sim_cost
                val_basic = sim_basic_rev
                val_maint = sim_len * c_maint
                val_adm = (sim_len * c_adm_m) + (sim_jeon * c_adm_jeon)
                val_sga = val_maint + val_adm
                
                pnl_dict = {
                    "구분": [
                        "가스 판매액", "가스 판매 원가", "수익 (가스판매수익)", "수익 (기본요금수익)", 
                        "판매관리비 (배관 유지비)", "판매관리비 (일반 관리비)", "판매관리비 (소계)", 
                        "감가상각비", "세전 수요개발 기대이익", "세후 당기 손익", "세후 수요개발 기대이익"
                    ]
                }
                
                npv_dict = {
                    "구분": [
                        "세후 수요개발 기대이익", "배관공사 투자금액", "시설 분담금", "기타 이익", 
                        "Free Cash Flow", "순현재가치(NPV) 환산", "미회수 투자액"
                    ]
                }
                
                net_inv = sim_inv - sim_contrib - sim_other
                npv_dict["초기투자"] = [0, -sim_inv, sim_contrib, sim_other, -net_inv, -net_inv, -net_inv]
                
                cum_pv = -net_inv
                
                for i, y in enumerate(years):
                    period = i + 1
                    current_dep = sim_inv / dep_period if (dep_period > 0 and period <= dep_period) else 0
                    current_ebit = (val_margin + val_basic) - val_sga - current_dep
                    current_ni = math.trunc(current_ebit * (1 - TAX))   # 엑셀 ROUNDDOWN과 동일
                    current_ocf = current_ni + current_dep
                    
                    pnl_dict[y] = [val_sales, val_cogs, val_margin, val_basic, val_maint, val_adm, val_sga, current_dep, current_ebit, current_ni, current_ocf]
                    
                    discounted_fcf = current_ocf / ((1 + RATE) ** period)
                    cum_pv += discounted_fcf
                    npv_dict[y] = [current_ocf, 0, 0, 0, current_ocf, discounted_fcf, cum_pv]
                    
                pnl_df = pd.DataFrame(pnl_dict)
                npv_df = pd.DataFrame(npv_dict)
                
                st.markdown("#### 📝 연도별 손익 계산")
                show_wide_table(pnl_df.style.format({y: "{:,.0f}" for y in years}), pnl_df)

                st.markdown("<br>", unsafe_allow_html=True)
                
                st.markdown("#### 💰 NPV 및 IRR 평가")
                format_dict = {"초기투자": "{:,.0f}"}
                format_dict.update({y: "{:,.0f}" for y in years})
                show_wide_table(npv_df.style.format(format_dict), npv_df)


# --------------------------------------------------------------------------
# [참고자료] 상품별 요금 단가표 (맨 하단)
# --------------------------------------------------------------------------
st.markdown("---")
st.subheader("📚 참고자료: 상품별 요금 단가표 (2026.8.1 기준)")
_ref_rows = []
for _name, _r in gas_rates.items():
    _ref_rows.append({
        "구분": "가정용" if _name in ("취사용", "개별난방용", "중앙난방용(중집용)")
                else ("일반용" if _name in ("영업용1(영업용)", "영업용2(목욕탕 등)", "업무난방용",
                                            "냉난방공조용(하절기외)", "냉난방공조용(하절기)") else "기타"),
        "상품": _name,
        "판매가격 (원/MJ)": _r["sales"],
        "사입가격 (원/MJ)": _r["purchase"],
        "단위 판매수익 (원/MJ)": _r["sales"] - _r["purchase"],
        "기본요금 적용": "적용" if _r["is_residential"] else "미적용",
    })
_ref_df = pd.DataFrame(_ref_rows)
def _hl_rate_row(row):
    if row["상품"] == selected_gas_type:                      # 현재 선택된 상품: 행 전체 노란색
        return ["background-color:#FFE699;font-weight:700"] * len(row)
    return ["background-color:#E6E8EC" if c in ("구분", "상품") else "" for c in row.index]   # 구분·상품 열: 회색


st.dataframe(
    _ref_df.style.apply(_hl_rate_row, axis=1)
          .format({"판매가격 (원/MJ)": "{:.4f}", "사입가격 (원/MJ)": "{:.4f}", "단위 판매수익 (원/MJ)": "{:.4f}"})
          .set_properties(**{"text-align": "center"})
          .set_table_styles([dict(selector="th", props=[("text-align", "center")])]),
    use_container_width=True, hide_index=True,
)
st.caption("※ 2026.8.1 기준, 2026.8.5 수정. 2026.8.18 이후 신규투자분부터 적용. 분석에 적용되는 단가는 좌측 사이드바의 '상품별 요금'에서 확인·수정할 수 있습니다. "
           "(회색 = 구분·상품 열, 노란색 = 현재 선택된 상품)")

st.subheader("📚 참고자료: 용도별 전당 월 사용량 [MJ/월] — 가정용 (수정 가능)")


def _usage_apply_edits():
    _ss = st.session_state
    _edits = _ss.get(f"usage_editor_{_ss.usage_reset_n}", {}).get("edited_rows", {})
    _df = _ss.usage_df.copy()
    for _ri, _ch in _edits.items():
        for _col, _val in _ch.items():
            if _col in _df.columns and _val is not None and float(_val) >= 0:
                _df.loc[int(_ri), _col] = float(_val)
    _ss.usage_df = _df


def _usage_reset():
    st.session_state.usage_df = _usage_default_df()
    st.session_state.usage_reset_n += 1


_usage_fmt = "localized" if _supports_localized_number_format() else "%d"
st.data_editor(
    st.session_state.usage_df, key=f"usage_editor_{st.session_state.usage_reset_n}", on_change=_usage_apply_edits,
    hide_index=True, use_container_width=True, disabled=["주택 유형"],
    column_config={c: st.column_config.NumberColumn(c, min_value=0, step=1, format=_usage_fmt) for c in USAGE_COLS.values()},
)
st.button("↩️ 기본값(2026.8.1 기준)으로 되돌리기", on_click=_usage_reset)
st.caption("※ 2026.8.1 기준, 2026.8.5 수정. 2026.8.18 이후 신규투자분부터 적용. 표의 숫자를 직접 고치면 위 '연간 판매량' 기본값에 바로 반영됩니다. "
           "연간 판매량 기본값 = 전수 × 월 사용량 × 12개월.")
