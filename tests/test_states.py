from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from muvluv_assist.maze.states import ScreenObservation, ScreenState, classify_screen
from muvluv_assist.vision.ocr import OcrEngine, OcrLine, parse_int, parse_ratio
from muvluv_assist.vision.roi import (
    ORE_PILL_BOX,
    PROGRESS_BOX,
    START_AREA_DIGITS_BOX,
    Box,
    crop_canonical,
    pil_to_bgr,
)


def _find_capture_dir() -> Path:
    found_explore = False
    for parent in Path(__file__).resolve().parents:
        explore_dir = parent / "explore_captures"
        if explore_dir.is_dir():
            found_explore = True
            candidate = explore_dir / "run_20261127_083507"
            if candidate.is_dir():
                return candidate
    if not found_explore:
        pytest.skip("local explore_captures/ folder is absent")
    raise AssertionError("explore_captures/ exists but run_20261127_083507 is missing")


def _load_frame(prefix: str) -> np.ndarray:
    cap_dir = _find_capture_dir()
    matches = sorted(cap_dir.glob(f"{prefix}_*.png"))
    assert matches, f"Missing capture frame with prefix {prefix}"
    bgr = cv2.imread(str(matches[0]), cv2.IMREAD_COLOR)
    assert bgr is not None
    return bgr


@pytest.fixture(scope="module")
def ocr_engine() -> OcrEngine:
    return OcrEngine()


def test_parse_helpers_and_ocr_validation(ocr_engine: OcrEngine):
    assert parse_int("020") == 20
    assert parse_int("Ore: 1,296") == 1296
    assert parse_int("no digits") is None
    assert parse_ratio("Progress 2/5") == "2/5"
    assert parse_ratio("4/10") == "4/10"
    assert parse_ratio("none") is None

    with pytest.raises(ValueError):
        ocr_engine.read_lines(np.zeros((0, 10, 3), dtype=np.uint8))

    blank = np.zeros((48, 120, 3), dtype=np.uint8)
    assert ocr_engine.read_lines(blank) == []
    assert ocr_engine.read_text(blank) == ""
    assert ocr_engine.read_int(blank) is None


def test_find_capture_dir_skips_when_explore_captures_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    fake_test_file = tmp_path / "tests" / "test_states.py"
    fake_test_file.parent.mkdir(parents=True)
    monkeypatch.setattr(sys.modules[__name__], "__file__", str(fake_test_file))

    with pytest.raises(pytest.skip.Exception, match="explore_captures"):
        _find_capture_dir()

    (tmp_path / "explore_captures").mkdir()
    with pytest.raises(AssertionError, match="run_20261127_083507"):
        _find_capture_dir()


def test_ocr_engine_reads_tiny_upscaled_crop(ocr_engine: OcrEngine):
    # Tiny 24px-tall synthetic label triggers the <40px 2x upscale path.
    img = Image.new("RGB", (180, 24), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=18)
    draw.text((8, 2), "209", fill=(20, 20, 20), font=font)
    tiny_bgr = pil_to_bgr(img)
    lines = ocr_engine.read_lines(tiny_bgr, enhance=False)
    assert lines and isinstance(lines[0], OcrLine)
    assert isinstance(lines[0].box, Box)
    assert 0 <= lines[0].box.x1 < lines[0].box.x2 <= 180
    assert 0 <= lines[0].box.y1 < lines[0].box.y2 <= 24
    assert ocr_engine.read_int(tiny_bgr) == 209


def test_ocr_engine_reads_real_crops(ocr_engine: OcrEngine):
    f0007 = _load_frame("frame_0007")
    assert ocr_engine.read_int(crop_canonical(f0007, START_AREA_DIGITS_BOX)) == 20

    f0292 = _load_frame("frame_0292")
    assert ocr_engine.read_int(crop_canonical(f0292, ORE_PILL_BOX)) == 209

    f0063 = _load_frame("frame_0063")
    assert parse_ratio(ocr_engine.read_text(crop_canonical(f0063, PROGRESS_BOX))) == "2/5"


def test_dark_backed_defeat_and_victory_with_pink_cta_not_shadowed_by_event(
    ocr_engine: OcrEngine,
):
    font_lg = ImageFont.load_default(size=96)
    font_sm = ImageFont.load_default(size=44)

    for title, subtitle, cta, expected in (
        ("DEFEAT", "Operation Failed", "Retire", ScreenState.DEFEAT),
        ("VICTORY", "Area Cleared", "Next", ScreenState.VICTORY),
        ("CTORY", "Area Cleared", "Next", ScreenState.VICTORY),
    ):
        # Solid dark backdrop (#0c0c0c) in top-right (_SPLIT_DARK_BOX) + banner below y=115
        # + full-coverage pink button in BOTTOM_RIGHT_CTA_BOX (1530, 800, 1845, 985).
        img = Image.new("RGB", (1920, 1013), (12, 12, 12))
        draw = ImageDraw.Draw(img)
        draw.rectangle((420, 180, 1500, 470), fill=(68, 24, 38), outline=(235, 220, 225), width=4)
        draw.text((710, 210), title, fill=(255, 240, 240), font=font_lg)
        draw.text((710, 345), subtitle, fill=(235, 205, 210), font=font_sm)
        draw.rectangle((220, 540, 1450, 820), fill=(210, 220, 235), outline=(90, 140, 200), width=3)
        draw.rectangle((1540, 830, 1835, 970), fill=(250, 70, 145))
        draw.text((1635, 875), cta, fill=(255, 255, 255), font=font_sm)
        bgr = pil_to_bgr(img)

        obs = classify_screen(bgr, ocr_engine)
        assert obs.state == expected, f"Expected {expected} for {title}, got {obs}"


def test_synthetic_defeat_and_unknown_and_transition(ocr_engine: OcrEngine):
    # Realistic dark-themed screen with defeat banner text (must not look like a blank fade).
    img = Image.new("RGB", (1920, 1013), (24, 34, 62))
    draw = ImageDraw.Draw(img)
    draw.rectangle((140, 120, 1780, 860), fill=(36, 48, 86), outline=(140, 180, 230), width=4)
    draw.rectangle((380, 160, 1540, 460), fill=(72, 22, 34), outline=(235, 210, 215), width=4)
    font_lg = ImageFont.load_default(size=96)
    font_sm = ImageFont.load_default(size=44)
    draw.text((735, 200), "DEFEAT", fill=(255, 240, 240), font=font_lg)
    draw.text((715, 335), "Operation Failed", fill=(235, 200, 200), font=font_sm)
    draw.rectangle((220, 520, 1700, 800), fill=(215, 225, 240), outline=(90, 140, 200), width=3)
    draw.rectangle((1600, 880, 1820, 960), fill=(210, 65, 130))
    draw.text((1660, 898), "Retire", fill=(255, 255, 255), font=font_sm)
    defeat_bgr = pil_to_bgr(img)

    obs = classify_screen(defeat_bgr, ocr_engine)
    assert isinstance(obs, ScreenObservation)
    assert obs.state == ScreenState.DEFEAT

    # High-contrast abstract stripes with no UI text -> UNKNOWN.
    rng = np.random.default_rng(42)
    abstract = rng.integers(0, 256, size=(1013, 1920, 3), dtype=np.uint8)
    abstract[:, ::2] = (30, 80, 140)
    unk = classify_screen(abstract, ocr_engine)
    assert unk.state == ScreenState.UNKNOWN

    # Pure white flash -> TRANSITION.
    white = np.full((1013, 1920, 3), 250, dtype=np.uint8)
    assert classify_screen(white, ocr_engine).state == ScreenState.TRANSITION


def test_ocr_engine_custom_injection_and_enum_coverage():
    expected_states = {
        "TITLE_SCREEN",
        "PROMO_POPUP",
        "OUTSIDE_MAZE",
        "SIM_HUB",
        "SIM_STAGE",
        "EXTRACURRICULAR",
        "IDLE_ACTIVITY",
        "EXERCISES",
        "LOBBY",
        "QUEST_PREP",
        "COMBAT",
        "VICTORY",
        "DEFEAT",
        "SELECT_RELIC",
        "SELECT_ROUTE",
        "EVENT",
        "REST",
        "SHOP",
        "SUPPORT_TYPE",
        "SUPPORT_LIST",
        "SELECT_HELPER",
        "SEARCH_RESULTS",
        "TUNE_UP",
        "TRANSITION",
        "UNKNOWN",
    }
    assert {s.value for s in ScreenState} == expected_states

    class FakeResult:
        txts = ("  Route  ", "")
        scores = (0.98, 0.1)
        boxes = np.array([[[20.0, 10.0], [100.0, 10.0], [100.0, 30.0], [20.0, 30.0]]])

    fake_ocr = OcrEngine(engine=lambda img: FakeResult())
    tiny = np.zeros((20, 80, 3), dtype=np.uint8)
    lines = fake_ocr.read_lines(tiny, enhance=False)
    assert len(lines) == 1
    assert lines[0].text == "Route"
    assert lines[0].score == pytest.approx(0.98)
    # 2x upscale of <40px crop is mapped back into [0, 80] x [0, 20].
    assert lines[0].box == Box(10, 5, 50, 15)


def test_real_capture_screen_states(ocr_engine: OcrEngine):
    # Note on explore_captures/run_20261127_083507 actual frame contents:
    # - frame_0189 is SELECT_ROUTE (3/5); actual REST screens are frame_0191 and frame_0194.
    # - frame_0280 is SELECT_RELIC (4/10); actual support sequence is 0281 (SUPPORT_TYPE),
    #   0282 (SUPPORT_LIST), 0283 (polka-dot transition veil), 0284 (SELECT_HELPER).
    cases: list[tuple[str, ScreenState, int | None, str | None, int | None]] = [
        ("frame_0001", ScreenState.OUTSIDE_MAZE, None, None, None),
        ("frame_0003", ScreenState.OUTSIDE_MAZE, None, None, None),
        ("frame_0007", ScreenState.LOBBY, 20, None, None),
        ("frame_0435", ScreenState.LOBBY, 25, None, None),
        ("frame_0009", ScreenState.QUEST_PREP, None, None, None),
        ("frame_0093", ScreenState.COMBAT, None, None, None),
        ("frame_0032", ScreenState.VICTORY, None, None, None),
        ("frame_0034", ScreenState.SELECT_RELIC, None, "0/5", 44),
        ("frame_0280", ScreenState.SELECT_RELIC, None, "4/10", 209),
        ("frame_0063", ScreenState.SELECT_ROUTE, None, "2/5", 88),
        ("frame_0102", ScreenState.SELECT_ROUTE, None, "4/5", 198),
        ("frame_0141", ScreenState.SELECT_ROUTE, None, "1/5", 44),
        ("frame_0189", ScreenState.SELECT_ROUTE, None, "3/5", 148),
        ("frame_0316", ScreenState.SELECT_ROUTE, None, "6/10", 218),
        ("frame_0240", ScreenState.EVENT, None, None, None),
        ("frame_0243", ScreenState.EVENT, None, None, None),
        ("frame_0191", ScreenState.REST, None, None, None),
        ("frame_0194", ScreenState.REST, None, None, None),
        ("frame_0292", ScreenState.SHOP, None, None, 209),
        ("frame_0281", ScreenState.SUPPORT_TYPE, None, None, 209),
        ("frame_0282", ScreenState.SUPPORT_LIST, None, None, 209),
        ("frame_0283", ScreenState.TRANSITION, None, None, None),
        ("frame_0284", ScreenState.SELECT_HELPER, None, None, None),
        ("frame_0116", ScreenState.SEARCH_RESULTS, 23, "5/5", 296),
        ("frame_0118", ScreenState.TUNE_UP, None, None, 296),
        ("frame_0217", ScreenState.TUNE_UP, None, None, 246),
        ("frame_0425", ScreenState.TUNE_UP, None, None, 344),
        ("frame_0426", ScreenState.TUNE_UP, None, None, 0),
        ("frame_0430", ScreenState.PROMO_POPUP, None, None, None),
        ("frame_0431", ScreenState.PROMO_POPUP, None, None, None),
        ("frame_0167", ScreenState.TRANSITION, None, None, None),
        ("frame_0387", ScreenState.TRANSITION, None, None, None),
    ]

    for prefix, expected_state, exp_area, exp_progress, exp_ore in cases:
        bgr = _load_frame(prefix)
        obs = classify_screen(bgr, ocr_engine)
        assert obs.state == expected_state, f"{prefix}: expected {expected_state}, got {obs}"
        if exp_area is not None:
            assert obs.area == exp_area, f"{prefix}: expected area={exp_area}, got {obs.area}"
        if exp_progress is not None:
            assert obs.progress == exp_progress, (
                f"{prefix}: expected progress={exp_progress}, got {obs.progress}"
            )
        if exp_ore is not None:
            assert obs.ore == exp_ore, f"{prefix}: expected ore={exp_ore}, got {obs.ore}"


def test_scaled_resolution_and_ocr_call_budget(ocr_engine: OcrEngine):
    class CountingOcr:
        def __init__(self, inner: OcrEngine) -> None:
            self._inner = inner
            self.calls = 0

        def read_lines(self, bgr_crop: np.ndarray, enhance: bool = True) -> list[OcrLine]:
            self.calls += 1
            return self._inner.read_lines(bgr_crop, enhance=enhance)

        def read_text(self, bgr_crop: np.ndarray, enhance: bool = True) -> str:
            self.calls += 1
            return self._inner.read_text(bgr_crop, enhance=enhance)

        def read_int(self, bgr_crop: np.ndarray) -> int | None:
            self.calls += 1
            return self._inner.read_int(bgr_crop)

    f0063 = _load_frame("frame_0063")
    scaled = cv2.resize(f0063, (1280, 675), interpolation=cv2.INTER_AREA)
    counter = CountingOcr(ocr_engine)
    obs = classify_screen(scaled, counter)  # type: ignore[arg-type]
    assert obs.state == ScreenState.SELECT_ROUTE
    assert obs.progress == "2/5"
    assert obs.ore == 88
    assert counter.calls <= 5


def test_ui_graph_extracurricular_idle_and_exercises_nodes():
    from muvluv_assist.maze.ui_graph import resolve_ui_graph

    # 1. Quest Hub (QuestTop) + Footer
    quest_hub_ui = {
        "ok": True,
        "active_screen": "QuestTop",
        "buttons": [
            {"name": "Mining", "path": "GameUi/QuestTop/Container/Mining/Mining", "text": "Extracurricular Activities", "x": 420, "y": 540, "interactable": True},
            {"name": "TacticExercises", "path": "GameUi/QuestTop/Container/TacticExercises/TacticExercises", "text": "Exercises", "x": 830, "y": 540, "interactable": True},
            {"name": "SimulateBattle", "path": "GameUi/QuestTop/Container/SimulateBattle/SimulateBattle", "text": "Simulate Battle", "x": 1245, "y": 590, "interactable": True},
            {"name": "HomeButton", "path": "FooterUi/FooterFrame/HomeButtonContainer/HomeButton", "text": "Home", "x": 220, "y": 953, "interactable": True},
            {"name": "QuestButton", "path": "FooterUi/FooterFrame/QuestButtonContainer/QuestButton", "text": "Quest", "x": 1158, "y": 953, "interactable": True},
        ],
    }
    quest_match = resolve_ui_graph(quest_hub_ui, {"in_battle": False})
    assert quest_match.state == ScreenState.OUTSIDE_MAZE
    assert quest_match.buttons["quest_extracurricular"] == (420, 540)
    assert quest_match.buttons["quest_exercises"] == (830, 540)
    assert quest_match.buttons["simulate_battle"] == (1245, 590)
    assert quest_match.buttons["home_tab"] == (220, 953)
    assert quest_match.buttons["quest_tab"] == (1158, 953)
    assert "result_home" not in quest_match.buttons

    # 2. Home (IdleActivity entry + Footer)
    home_ui = {
        "ok": True,
        "active_screen": "Home",
        "buttons": [
            {"name": "IdleActivityButton Variant", "path": "ContentPanelUi/Layout/IdleActivityButtonContainer/IdleActivityButton Variant", "text": "", "x": 1640, "y": 780, "interactable": True},
            {"name": "HomeButton", "path": "FooterUi/FooterFrame/HomeButtonContainer/HomeButton", "text": "Home", "x": 220, "y": 953, "interactable": True},
            {"name": "QuestButton", "path": "FooterUi/FooterFrame/QuestButtonContainer/QuestButton", "text": "Quest", "x": 1158, "y": 953, "interactable": True},
        ],
    }
    home_match = resolve_ui_graph(home_ui, {"in_battle": False})
    assert home_match.state == ScreenState.OUTSIDE_MAZE
    assert home_match.buttons["home_idle_activity"] == (1640, 780)
    assert home_match.buttons["home_tab"] == (220, 953)

    # 3. VolunteerWindow (DialogCloseButton & Close BEFORE BackGround; must NOT be PROMO_POPUP)
    volunteer_ui = {
        "ok": True,
        "active_screen": "QuestTop",
        "buttons": [
            {"name": "DialogCloseButton", "path": "Frame/UpperRight/DialogCloseButtonContainer/DialogCloseButton", "text": "", "x": 1490, "y": 140, "interactable": True},
            {"name": "Cancel Button Variant", "path": "Frame/UnderCenter/Buttons/Cancel Button Variant", "text": "Close", "x": 620, "y": 870, "interactable": True},
            {"name": "Ok Button Variant", "path": "Frame/UnderCenter/Buttons/Ok Button Variant", "text": "Collect All", "x": 960, "y": 870, "interactable": True},
            {"name": "Custom First Button", "path": "Frame/UnderCenter/Buttons/Custom First Button", "text": "Do All", "x": 1300, "y": 870, "interactable": True},
            {"name": "Scale Button Variant Update", "path": "Body/UpperRight/UpdateContainer/Scale Button Variant Update", "text": "100", "x": 1360, "y": 240, "interactable": True},
            {"name": "Button", "path": "SafeArea/GameUi/VolunteerWindow/ModalFrame Variant/Body/VolunteerScrollView Variant/Content/0/Button", "text": "", "x": 960, "y": 400, "interactable": True},
            {"name": "Button", "path": "SafeArea/GameUi/VolunteerWindow/ModalFrame Variant/Body/VolunteerScrollView Variant/Content/1/Button", "text": "", "x": 960, "y": 540, "interactable": True},
            {"name": "BackGround", "path": "SafeArea/GameUi/VolunteerWindow/ModalFrame Variant/BackGround", "text": "", "x": 960, "y": 506, "interactable": True},
        ],
    }
    vol_match = resolve_ui_graph(volunteer_ui, {"in_battle": False})
    assert vol_match.state == ScreenState.EXTRACURRICULAR
    assert vol_match.buttons["volunteer_collect_all"] == (960, 870)
    assert vol_match.buttons["volunteer_do_all"] == (1300, 870)
    assert vol_match.buttons["volunteer_refresh"] == (1360, 240)
    assert vol_match.buttons["volunteer_close"] == (620, 870)
    assert "popup_close" not in vol_match.buttons
    assert vol_match.metadata["volunteer_refresh_cost"] == 100
    assert vol_match.metadata["volunteer_cards_count"] == 2

    # VolunteerWindow with only DialogCloseButton -> close_x maps to volunteer_close
    volunteer_x_only = {
        "ok": True,
        "active_screen": "QuestTop",
        "buttons": [
            {"name": "DialogCloseButton", "path": "Frame/UpperRight/DialogCloseButtonContainer/DialogCloseButton", "text": "", "x": 1490, "y": 140, "interactable": True},
            {"name": "BackGround", "path": "SafeArea/GameUi/VolunteerWindow/ModalFrame Variant/BackGround", "text": "", "x": 960, "y": 506, "interactable": True},
        ],
    }
    vol_x_match = resolve_ui_graph(volunteer_x_only, {"in_battle": False})
    assert vol_x_match.state == ScreenState.EXTRACURRICULAR
    assert vol_x_match.buttons["volunteer_close"] == (1490, 140)
    assert "popup_close" not in vol_x_match.buttons

    # 4. VolunteerBulkActivityWindow
    bulk_ui = {
        "ok": True,
        "active_screen": "QuestTop",
        "buttons": [
            {"name": "Ok Button Variant", "path": "Frame/UnderCenter/Buttons/Ok Button Variant", "text": "OK", "x": 1120, "y": 760, "interactable": True},
            {"name": "Cancel Button Variant", "path": "Frame/UnderCenter/Buttons/Cancel Button Variant", "text": "Close", "x": 800, "y": 760, "interactable": True},
            {"name": "BackGround", "path": "SafeArea/GameUi/VolunteerBulkActivityWindow/ModalFrame Variant/BackGround", "text": "", "x": 960, "y": 506, "interactable": True},
        ],
    }
    bulk_match = resolve_ui_graph(bulk_ui, {"in_battle": False})
    assert bulk_match.state == ScreenState.EXTRACURRICULAR
    assert bulk_match.buttons["volunteer_bulk_ok"] == (1120, 760)
    assert bulk_match.buttons["volunteer_bulk_cancel"] == (800, 760)
    assert "popup_close" not in bulk_match.buttons

    # 5. IdleActivityWindow (must NOT be PROMO_POPUP)
    idle_ui = {
        "ok": True,
        "active_screen": "Home",
        "buttons": [
            {"name": "DialogCloseButton", "path": "Frame/UpperRight/DialogCloseButtonContainer/DialogCloseButton", "text": "", "x": 1450, "y": 150, "interactable": True},
            {"name": "Cancel Button Variant", "path": "Frame/UnderCenter/Buttons/Cancel Button Variant", "text": "Close", "x": 680, "y": 840, "interactable": True},
            {"name": "Receive Button Variant", "path": "Frame/UnderCenter/Buttons/Receive Button Variant", "text": "Collect", "x": 1240, "y": 840, "interactable": True},
            {"name": "TimeSaving Button Variant", "path": "Body/TimeSaving Button Variant", "text": "50", "x": 960, "y": 840, "interactable": True},
            {"name": "BackGround", "path": "SafeArea/GameUi/IdleActivityWindow/IdleActivityModalFrame Variant/BackGround", "text": "", "x": 960, "y": 506, "interactable": True},
        ],
    }
    idle_match = resolve_ui_graph(idle_ui, {"in_battle": False})
    assert idle_match.state == ScreenState.IDLE_ACTIVITY
    assert idle_match.buttons["idle_collect"] == (1240, 840)
    assert idle_match.buttons["idle_time_saving"] == (960, 840)
    assert idle_match.buttons["idle_close"] == (680, 840)
    assert "popup_close" not in idle_match.buttons
    assert idle_match.metadata["idle_time_saving_cost"] == 50

    # IdleActivityWindow with only DialogCloseButton -> close_x maps to idle_close
    idle_x_only = {
        "ok": True,
        "active_screen": "Home",
        "buttons": [
            {"name": "DialogCloseButton", "path": "Frame/UpperRight/DialogCloseButtonContainer/DialogCloseButton", "text": "", "x": 1450, "y": 150, "interactable": True},
            {"name": "BackGround", "path": "SafeArea/GameUi/IdleActivityWindow/IdleActivityModalFrame Variant/BackGround", "text": "", "x": 960, "y": 506, "interactable": True},
        ],
    }
    idle_x_match = resolve_ui_graph(idle_x_only, {"in_battle": False})
    assert idle_x_match.state == ScreenState.IDLE_ACTIVITY
    assert idle_x_match.buttons["idle_close"] == (1450, 150)
    assert "popup_close" not in idle_x_match.buttons

    # RewardModalWindow stacked on top of IdleActivityWindow -> PROMO_POPUP
    idle_plus_reward_ui = {
        "ok": True,
        "active_screen": "Home",
        "buttons": idle_ui["buttons"]
        + [
            {"name": "Ok Button Variant", "path": "SafeArea/GameUi/RewardModalWindow/ModalFrame Reward Variant/Frame/UnderCenter/Buttons/Ok Button Variant", "text": "OK", "x": 960, "y": 915, "interactable": True},
        ],
    }
    reward_over_idle = resolve_ui_graph(idle_plus_reward_ui, {"in_battle": False})
    assert reward_over_idle.state == ScreenState.PROMO_POPUP
    assert reward_over_idle.buttons["popup_close"] == (960, 915)

    # 6. SchoolTacticalExercise (Exercises; must NOT be SIM_STAGE)
    exercises_ui = {
        "ok": True,
        "active_screen": "SchoolTacticalExercise",
        "buttons": [
            {"name": "Button", "path": "SafeArea/GameUi/SchoolTacticalExercise/Rewards/SchoolTacticalExerciseRewardCell (0)/Button", "text": "", "x": 450, "y": 720, "interactable": True},
            {"name": "Scale Button Variant Preparation", "path": "Footer/Scale Button Variant Preparation", "text": "Ready", "x": 1720, "y": 940, "interactable": True},
            {"name": "Scale Button Variant Exchange", "path": "Header/Scale Button Variant Exchange", "text": "Exchange", "x": 1480, "y": 120, "interactable": True},
            {"name": "RightArrow", "path": "Center/MiddleRight/Container/RightArrow", "text": "", "x": 1840, "y": 506, "interactable": True},
            {"name": "Scale Button Variant Ranking", "path": "Center/MiddleRight/ButtonContainer/Scale Button Variant Ranking", "text": "Ranking", "x": 1680, "y": 240, "interactable": True},
        ],
    }
    ex_match = resolve_ui_graph(exercises_ui, {"in_battle": False})
    assert ex_match.state == ScreenState.EXERCISES
    assert ex_match.buttons["exercises_ready"] == (1720, 940)
    assert ex_match.buttons["exercises_exchange"] == (1480, 120)
    assert ex_match.buttons["exercises_right_arrow"] == (1840, 506)
    assert ex_match.buttons["exercises_ranking"] == (1680, 240)
    assert "sim_ready" not in ex_match.buttons
    assert "arrow_right" not in ex_match.buttons


def test_ui_graph_stacked_reward_modal_close_does_not_map_to_volunteer_or_idle_close():
    from muvluv_assist.maze.ui_graph import resolve_ui_graph

    stacked_idle_close = {
        "ok": True,
        "active_screen": "Home",
        "buttons": [
            {
                "name": "BackGround",
                "path": "SafeArea/GameUi/IdleActivityWindow/IdleActivityModalFrame Variant/BackGround",
                "text": "",
                "x": 960,
                "y": 506,
                "interactable": True,
            },
            {
                "name": "Cancel Button Variant",
                "path": "Frame/UnderCenter/Buttons/Cancel Button Variant",
                "text": "Close",
                "x": 680,
                "y": 840,
                "interactable": True,
            },
            {
                "name": "Close Button",
                "path": "SafeArea/GameUi/RewardModalWindow/ModalFrame Reward Variant/Frame/UnderCenter/Buttons/Close Button",
                "text": "Close",
                "x": 960,
                "y": 915,
                "interactable": True,
            },
        ],
    }
    match = resolve_ui_graph(stacked_idle_close, {"in_battle": False})
    assert match.state == ScreenState.PROMO_POPUP
    assert match.buttons["popup_close"] == (960, 915)
    assert "idle_close" not in match.buttons

    stacked_volunteer_close = {
        "ok": True,
        "active_screen": "QuestTop",
        "buttons": [
            {
                "name": "BackGround",
                "path": "SafeArea/GameUi/VolunteerWindow/ModalFrame Variant/BackGround",
                "text": "",
                "x": 960,
                "y": 506,
                "interactable": True,
            },
            {
                "name": "Cancel Button Variant",
                "path": "Frame/UnderCenter/Buttons/Cancel Button Variant",
                "text": "Close",
                "x": 620,
                "y": 870,
                "interactable": True,
            },
            {
                "name": "Close Button",
                "path": "SafeArea/GameUi/RewardModalWindow/ModalFrame Reward Variant/Frame/UnderCenter/Buttons/Close Button",
                "text": "Close",
                "x": 960,
                "y": 915,
                "interactable": True,
            },
        ],
    }
    match_v = resolve_ui_graph(stacked_volunteer_close, {"in_battle": False})
    assert match_v.state == ScreenState.PROMO_POPUP
    assert match_v.buttons["popup_close"] == (960, 915)
    assert "volunteer_close" not in match_v.buttons


def test_party_setup_with_explore_cta_not_misclassified_as_quest_hub(
    ocr_engine: OcrEngine,
):
    font_lg = ImageFont.load_default(size=36)
    font_sm = ImageFont.load_default(size=28)

    def _make_screen(badge_text: str, *, with_explore: bool) -> np.ndarray:
        img = Image.new("RGB", (1920, 1013), (24, 42, 82))
        draw = ImageDraw.Draw(img)
        draw.rectangle((180, 180, 1740, 760), fill=(215, 225, 240), outline=(90, 140, 200), width=4)
        draw.rectangle((240, 240, 620, 700), fill=(48, 72, 118))
        if badge_text:
            draw.rectangle((130, 18, 460, 84), fill=(245, 248, 252))
            draw.text((150, 32), badge_text, fill=(30, 40, 60), font=font_sm)
        if with_explore:
            draw.rectangle((1540, 820, 1850, 975), fill=(245, 70, 145))
            draw.text((1660, 912), "Explore", fill=(255, 255, 255), font=font_lg)
        else:
            draw.rectangle((1540, 820, 1850, 975), fill=(240, 244, 250))
            draw.text((1630, 912), "Recruit Shop", fill=(35, 45, 60), font=font_sm)
        return pil_to_bgr(img)

    # Even if badge is truncated/noisy ("Quest", "Quest Preparat", "Quest Party", "Maze Dive", or ""),
    # visible Explore CTA must always classify as QUEST_PREP rather than OUTSIDE_MAZE/LOBBY.
    for badge in ("Quest Preparation", "Quest Preparat", "Quest Party", "Quest", "Maze Dive", ""):
        obs = classify_screen(_make_screen(badge, with_explore=True), ocr_engine)
        assert obs.state == ScreenState.QUEST_PREP, f"badge={badge!r} got {obs}"

    # Actual Quest Hub (badge="Quest", no Explore CTA) still classifies as OUTSIDE_MAZE.
    quest_hub_obs = classify_screen(_make_screen("Quest", with_explore=False), ocr_engine)
    assert quest_hub_obs.state == ScreenState.OUTSIDE_MAZE
    assert "quest" in quest_hub_obs.header_text.lower()


def test_classify_screen_recognizes_exercises_finish_banner_and_node_ids(
    ocr_engine: OcrEngine,
):
    font_xl = ImageFont.load_default(size=72)
    font_lg = ImageFont.load_default(size=44)
    font_sm = ImageFont.load_default(size=28)

    # 1. Exercises FINISH screenshot (FINISH banner + Battle Report + pink Next CTA)
    finish_img = Image.new("RGB", (1920, 1013), (22, 46, 98))
    draw = ImageDraw.Draw(finish_img)
    draw.rectangle((620, 120, 1300, 260), fill=(245, 248, 252))
    draw.text((810, 145), "FINISH", fill=(245, 70, 145), font=font_xl)
    draw.rectangle((400, 310, 1520, 770), fill=(245, 248, 252))
    draw.rectangle((390, 890, 710, 965), fill=(245, 248, 252))
    draw.text((415, 908), "Battle Report", fill=(30, 40, 60), font=font_sm)
    draw.rectangle((1540, 810, 1840, 960), fill=(245, 70, 145))
    draw.text((1640, 865), "Next", fill=(255, 255, 255), font=font_lg)
    finish_obs = classify_screen(pil_to_bgr(finish_img), ocr_engine)
    assert finish_obs.state == ScreenState.VICTORY
    assert finish_obs.node_id == "ResultFinish"

    def _make_badged_frame(badge: str, *, ready_btn: bool = False) -> np.ndarray:
        img = Image.new("RGB", (1920, 1013), (22, 46, 98))
        d = ImageDraw.Draw(img)
        d.rectangle((180, 180, 1740, 760), fill=(215, 225, 240), outline=(90, 140, 200), width=4)
        d.rectangle((130, 18, 460, 84), fill=(245, 248, 252))
        d.text((145, 32), badge, fill=(30, 40, 60), font=font_sm)
        if ready_btn:
            d.rectangle((1585, 895, 1895, 985), fill=(245, 70, 145))
            d.text((1675, 920), "Ready", fill=(255, 255, 255), font=font_lg)
        return pil_to_bgr(img)

    # 2. Home, Quest Hub, Sim Hub, Sim Stage, Exercises -> canonical node_ids
    home_obs = classify_screen(_make_badged_frame("Home"), ocr_engine)
    assert home_obs.state == ScreenState.OUTSIDE_MAZE
    assert home_obs.node_id == "Home"

    quest_obs = classify_screen(_make_badged_frame("Quest"), ocr_engine)
    assert quest_obs.state == ScreenState.OUTSIDE_MAZE
    assert quest_obs.node_id == "QuestTop"

    sim_hub_obs = classify_screen(_make_badged_frame("Battle Simulation"), ocr_engine)
    assert sim_hub_obs.state == ScreenState.SIM_HUB
    assert sim_hub_obs.node_id == "Simulate"

    sim_stage_obs = classify_screen(
        _make_badged_frame("Battle Simulation", ready_btn=True), ocr_engine
    )
    assert sim_stage_obs.state == ScreenState.SIM_STAGE
    assert sim_stage_obs.node_id == "SimulateStageSelection"

    ex_obs = classify_screen(_make_badged_frame("Tactical Exercises"), ocr_engine)
    assert ex_obs.state == ScreenState.EXERCISES
    assert ex_obs.node_id == "SchoolTacticalExercise"

    # 3. Defeat -> ResultDefeat
    defeat_img = Image.new("RGB", (1920, 1013), (24, 34, 62))
    d_def = ImageDraw.Draw(defeat_img)
    d_def.rectangle((380, 160, 1540, 460), fill=(72, 22, 34), outline=(235, 210, 215), width=4)
    d_def.text((735, 200), "DEFEAT", fill=(255, 240, 240), font=ImageFont.load_default(size=96))
    d_def.rectangle((220, 520, 1700, 800), fill=(215, 225, 240))
    defeat_obs = classify_screen(pil_to_bgr(defeat_img), ocr_engine)
    assert defeat_obs.state == ScreenState.DEFEAT
    assert defeat_obs.node_id == "ResultDefeat"

