import re
from datetime import datetime
import streamlit as st
import numpy as np
from PIL import Image, ImageOps, ImageEnhance
import easyocr

# ==================== 페이지 기본 설정 ====================
st.set_page_config(
    page_title="학내 주차단속 블랙리스트 스캐너",
    page_icon="🚨",
    layout="centered",
    initial_sidebar_state="collapsed"
)

# 모바일 가독성을 높이는 커스텀 스타일
st.markdown("""
<style>
    .block-container {
        padding-top: 1.5rem;
        padding-bottom: 2rem;
        max-width: 520px;
    }
    div[data-testid="stCameraInput"] video {
        border-radius: 12px;
    }
</style>
""", unsafe_allow_html=True)

# ==================== 세션 상태 초기화 ====================
# 아래 따옴표(""" ~ """) 사이에 차량번호를 한 줄에 하나씩 붙여넣으세요.
# 사유를 함께 적으려면 "차량번호 / 사유" 형식으로 적어주세요. (예: 12가3456 / 상습 무단주차)
RAW_BLACKLIST_TEXT = """
12가3456 / 상습 무단주차 (경고 3회 누적)
123나4567 / 미등록 외부 장기방치 차량
45다6789 / 소방차 전용구역 주차 위반
69어4111 / 상시무단주차
"""


def parse_raw_blacklist(raw_text: str) -> list[dict]:
    """여러 줄로 붙여넣은 텍스트에서 차량번호와 사유를 파싱해 리스트로 반환합니다."""
    parsed_items = []
    seen_plates = set()

    for line in (raw_text or "").splitlines():
        trimmed = line.strip()
        if not trimmed or trimmed.startswith("#"):
            continue

        if "/" in trimmed:
            plate_part, reason_part = trimmed.split("/", 1)
            reason = reason_part.strip() or "사전 등록 블랙리스트"
        else:
            plate_part = trimmed
            reason = "사전 등록 블랙리스트"

        plate = normalize_plate(plate_part)
        if plate and plate not in seen_plates:
            seen_plates.add(plate)
            parsed_items.append({
                "plate": plate,
                "reason": reason,
                "created_at": "코드 등록"
            })

    return parsed_items


DEFAULT_BLACKLIST = parse_raw_blacklist(RAW_BLACKLIST_TEXT)

if "blacklist" not in st.session_state:
    st.session_state.blacklist = [item.copy() for item in DEFAULT_BLACKLIST]

if "scan_history" not in st.session_state:
    st.session_state.scan_history = []

if "last_ocr_raw" not in st.session_state:
    st.session_state.last_ocr_raw = ""

if "last_parsed_plate" not in st.session_state:
    st.session_state.last_parsed_plate = ""

# ==================== OCR 엔진 캐싱 로드 ====================
@st.cache_resource(show_spinner="한국어 번호판 인식 엔진을 불러오는 중입니다 (최초 1회)...")
def load_ocr_reader():
    # CPU 환경(Streamlit Cloud 무료 티어)에서도 안정적으로 동작하도록 gpu=False 설정
    return easyocr.Reader(['ko', 'en'], gpu=False)

# ==================== 유틸리티 함수 ====================
def normalize_plate(text: str) -> str:
    """공백, 하이픈, 특수문자를 제거하고 한글과 숫자만 남깁니다."""
    if not text:
        return ""
    return re.sub(r"[^가-힣0-9]", "", text).strip()

def preprocess_image(pil_image: Image.Image) -> np.ndarray:
    """번호판 글자 인식률을 높이기 위해 흑백 변환 및 대비(Contrast)를 강화합니다."""
    gray = ImageOps.grayscale(pil_image)
    enhancer = ImageEnhance.Contrast(gray)
    enhanced = enhancer.enhance(1.8)
    return np.array(enhanced)

def parse_license_plate(raw_texts: list[str]) -> dict:
    """OCR 결과 리스트에서 한국 차량번호 패턴(숫자2~3 + 한글1 + 숫자4)을 추출합니다."""
    joined = "".join(raw_texts)
    cleaned = normalize_plate(joined)

    # 표준 한국 번호판 정규식
    match = re.search(r"(\d{2,3}[가-힣]\d{4})", cleaned)
    if match:
        extracted = match.group(1)
        return {
            "extracted": extracted,
            "is_exact_pattern": True,
            "last_four": extracted[-4:],
            "cleaned": cleaned
        }

    # 전체 패턴 실패 시 뒷자리 4자리 숫자 추출 시도
    last_four_match = re.search(r"(\d{4})$", cleaned)
    return {
        "extracted": cleaned if cleaned else "인식 실패",
        "is_exact_pattern": False,
        "last_four": last_four_match.group(1) if last_four_match else None,
        "cleaned": cleaned
    }

def add_scan_history(plate: str, status: str, note: str):
    """스캔 결과를 시간순으로 세션 이력에 저장합니다."""
    now_str = datetime.now().strftime("%H:%M:%S")
    st.session_state.scan_history.insert(0, {
        "plate": plate,
        "status": status,
        "note": note,
        "time": now_str
    })
    if len(st.session_state.scan_history) > 100:
        st.session_state.scan_history.pop()

# ==================== 블랙리스트 적발 팝업 모달 (4단계 핵심) ====================
@st.dialog("🚨 블랙리스트 차량 알림", width="small")
def show_blacklist_popup(plate: str, reason: str, is_exact: bool, detected_raw: str = ""):
    if is_exact:
        st.error("### 🚨 블랙리스트 차량 적발!")
        st.markdown(f"<h1 style='text-align:center; color:#dc2626; background:#fef2f2; padding:12px; border-radius:12px; border:2px solid #ef4444;'>{plate}</h1>", unsafe_allow_html=True)
        st.markdown(f"**등록 사유 / 비고:**\n> {reason}")
    else:
        st.warning("### ⚠️ 블랙리스트 유사 차량 (뒷자리 4자리 일치)")
        st.markdown(f"<h2 style='text-align:center; color:#b45309; background:#fffbeb; padding:12px; border-radius:12px; border:2px solid #f59e0b;'>{plate}</h2>", unsafe_allow_html=True)
        st.info(f"인식된 번호(`{detected_raw}`)의 뒷자리 4자리가 등록 차량과 일치합니다. 앞자리 한글을 육안으로 확인하세요.\n\n**등록 사유:** {reason}")

    if st.button("확인 (팝업 닫기)", type="primary", use_container_width=True):
        st.rerun()

def evaluate_plate(plate_text: str, last_four: str | None = None, trigger_modal: bool = True):
    """추출된 번호판을 블랙리스트와 대조하고 결과를 표시합니다."""
    target = normalize_plate(plate_text)
    if not target or target == "인식실패":
        st.warning("번호판을 정확히 읽지 못했습니다. 번호판이 화면 중앙에 크게 나오도록 다시 촬영하거나 아래에서 직접 수정해 주세요.")
        return

    four_digits = last_four or (target[-4:] if len(target) >= 4 else None)

    # 1) 완전 일치 검사
    exact_match = next((item for item in st.session_state.blacklist if item["plate"] == target), None)
    if exact_match:
        st.error(f"🚨 **블랙리스트 차량 일치: `{exact_match['plate']}`** — {exact_match['reason']}")
        if trigger_modal:
            add_scan_history(target, "BLACKLIST", exact_match["reason"])
            show_blacklist_popup(exact_match["plate"], exact_match["reason"], is_exact=True)
        return

    # 2) 뒷자리 4자리 일치 검사 (한글 오인식 대비)
    if four_digits and len(four_digits) == 4:
        partial_match = next((item for item in st.session_state.blacklist if item["plate"].endswith(four_digits)), None)
        if partial_match:
            st.warning(f"⚠️ **뒷자리 4자리 일치 의심 (`{partial_match['plate']}`)** — 앞자리 한글을 확인하세요.")
            if trigger_modal:
                add_scan_history(target, "SUSPECT", f"뒷자리 4자리 일치 ({partial_match['plate']})")
                show_blacklist_popup(partial_match["plate"], partial_match["reason"], is_exact=False, detected_raw=target)
            return

    # 3) 정상 차량
    st.success(f"✅ **정상 차량 (`{target}`)** — 블랙리스트에 등록되지 않은 차량입니다.")
    if trigger_modal:
        add_scan_history(target, "NORMAL", "이상 없음")

# ==================== 메인 UI 헤더 ====================
st.title("🚨 주차단속 블랙리스트 스캐너")
st.caption("휴대폰 카메라로 차량 번호판을 촬영하면 사전 등록된 블랙리스트와 즉시 대조합니다.")

reader = load_ocr_reader()

# 상단 3개 탭 구성
tab_scan, tab_list, tab_hist = st.tabs([
    "📷 번호판 스캔",
    f"🚨 블랙리스트 ({len(st.session_state.blacklist)})",
    f"📋 점검 이력 ({len(st.session_state.scan_history)})"
])

# ==================== 탭 1: 카메라 스캔 및 대조 ====================
with tab_scan:
    input_mode = st.radio(
        "입력 방식 선택",
        ["카메라 셔터 촬영", "사진 파일 업로드 (테스트용)"],
        horizontal=True,
        label_visibility="collapsed"
    )

    image_file = None
    if input_mode == "카메라 셔터 촬영":
        # 모바일 브라우저에서 카메라 셔터 UI 제공
        image_file = st.camera_input("번호판이 화면 가운데 크게 보이도록 맞춘 뒤 셔터를 누르세요.")
    else:
        image_file = st.file_uploader("차량 번호판 사진 선택", type=["jpg", "jpeg", "png", "webp"])

    if image_file is not None:
        pil_img = Image.open(image_file)
        file_signature = f"{image_file.name}_{image_file.size}"

        # 동일한 사진이 재렌더링될 때 중복 팝업 방지
        is_new_capture = st.session_state.get("last_processed_file") != file_signature

        with st.spinner("번호판 문자를 인식하고 블랙리스트와 대조 중입니다..."):
            processed_arr = preprocess_image(pil_img)
            ocr_results = reader.readtext(processed_arr, detail=0)
            parsed = parse_license_plate(ocr_results)

            st.session_state.last_ocr_raw = " ".join(ocr_results)
            st.session_state.last_parsed_plate = parsed["extracted"]
            st.session_state.last_processed_file = file_signature

        st.divider()
        col1, col2 = st.columns([2, 1])
        with col1:
            st.metric(label="인식된 차량번호", value=parsed["extracted"])
        with col2:
            st.caption("원본 추출 텍스트")
            st.code(st.session_state.last_ocr_raw or "없음", language=None)

        # 블랙리스트 대조 및 팝업 트리거
        evaluate_plate(parsed["extracted"], parsed["last_four"], trigger_modal=is_new_capture)

        # 오인식 시 즉시 수정해서 재대조할 수 있는 보조 입력창
        with st.expander("✏️ 번호판 글자가 잘못 인식되었나요? (수동 수정 및 재대조)"):
            with st.form("manual_check_form", clear_on_submit=False):
                edited_plate = st.text_input(
                    "차량번호 직접 수정",
                    value=parsed["extracted"] if parsed["extracted"] != "인식 실패" else "",
                    placeholder="예: 12가3456"
                )
                submitted = st.form_submit_button("수정된 번호로 블랙리스트 재조회", use_container_width=True)
                if submitted and edited_plate.strip():
                    evaluate_plate(edited_plate, trigger_modal=True)

# ==================== 탭 2: 블랙리스트 관리 ====================
with tab_list:
    st.subheader("블랙리스트 차량 등록")
    with st.form("add_blacklist_form", clear_on_submit=True):
        c1, c2 = st.columns([1.2, 1.8])
        with c1:
            new_plate = st.text_input("차량번호 *", placeholder="예: 12가3456")
        with c2:
            new_reason = st.text_input("단속 사유 (선택)", placeholder="예: 상습 무단주차")
        add_btn = st.form_submit_button("🚨 블랙리스트에 추가", type="primary", use_container_width=True)

        if add_btn:
            cleaned_new = normalize_plate(new_plate)
            if not cleaned_new:
                st.warning("차량번호를 입력해 주세요.")
            else:
                today_str = datetime.now().strftime("%m/%d")
                existing = next((x for x in st.session_state.blacklist if x["plate"] == cleaned_new), None)
                if existing:
                    existing["reason"] = new_reason.strip() or existing["reason"]
                    st.toast(f"'{cleaned_new}' 사유가 업데이트되었습니다.")
                else:
                    st.session_state.blacklist.insert(0, {
                        "plate": cleaned_new,
                        "reason": new_reason.strip() or "사전 등록 블랙리스트",
                        "created_at": today_str
                    })
                    st.toast(f"'{cleaned_new}' 등록 완료!")
                st.rerun()

    with st.expander("📋 여러 대 한 번에 일괄 등록하기"):
        bulk_text = st.text_area(
            "차량번호를 줄바꿈 또는 쉼표(,)로 구분해 붙여넣으세요.",
            placeholder="12가3456\n123나4567\n45다6789",
            height=110
        )
        if st.button("일괄 추가 실행", use_container_width=True):
            items = [normalize_plate(x) for x in re.split(r"[\n,]+", bulk_text) if normalize_plate(x)]
            if items:
                today_str = datetime.now().strftime("%m/%d")
                added_cnt = 0
                for p in items:
                    if not any(b["plate"] == p for b in st.session_state.blacklist):
                        st.session_state.blacklist.insert(0, {
                            "plate": p,
                            "reason": "일괄 등록 차량",
                            "created_at": today_str
                        })
                        added_cnt += 1
                st.success(f"신규 차량 {added_cnt}대가 등록되었습니다.")
                st.rerun()

    st.divider()
    search_kw = st.text_input("🔍 등록 차량 검색", placeholder="차량번호 또는 사유 검색...")
    filtered_list = [
        item for item in st.session_state.blacklist
        if normalize_plate(search_kw) in item["plate"] or search_kw.strip() in item["reason"]
    ] if search_kw.strip() else st.session_state.blacklist

    if not filtered_list:
        st.info("표시할 블랙리스트 차량이 없습니다.")
    else:
        for idx, item in enumerate(filtered_list):
            row_col1, row_col2 = st.columns([4, 1])
            with row_col1:
                st.markdown(f"**`{item['plate']}`** · <small>{item['created_at']}</small><br><span style='color:#64748b; font-size:0.85rem;'>{item['reason']}</span>", unsafe_allow_html=True)
            with row_col2:
                if st.button("삭제", key=f"del_{item['plate']}_{idx}"):
                    st.session_state.blacklist = [x for x in st.session_state.blacklist if x["plate"] != item["plate"]]
                    st.rerun()

# ==================== 탭 3: 점검 이력 ====================
with tab_hist:
    h_col1, h_col2 = st.columns([3, 1])
    with h_col1:
        st.subheader("스캔 점검 이력")
    with h_col2:
        if st.button("기록 비우기"):
            st.session_state.scan_history = []
            st.rerun()

    if not st.session_state.scan_history:
        st.info("아직 스캔한 차량 이력이 없습니다.")
    else:
        for h in st.session_state.scan_history:
            icon = "🚨" if h["status"] == "BLACKLIST" else ("⚠️" if h["status"] == "SUSPECT" else "✅")
            st.markdown(f"{icon} **{h['plate']}** (`{h['time']}`) — {h['note']}")
