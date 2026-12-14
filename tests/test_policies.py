from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from muvluv_assist.config import EventConfig, RouteConfig, ShopConfig, SupportConfig
from muvluv_assist.maze.policies import (
    RouteNode,
    choose_event_action,
    choose_relic_card,
    choose_route_node,
    choose_route_option_from_memory,
    choose_shop_action,
    choose_support_action,
    detect_route_nodes,
    find_active_route_column,
    read_lowest_squad_hp,
)
from muvluv_assist.maze.states import ScreenState
from muvluv_assist.vision.ocr import OcrEngine
from muvluv_assist.vision.roi import (
    CANONICAL_SIZE,
    EVENT_CHOICE_BOXES,
    RELIC_CARD_BOXES,
    SHOP_CARD_BOXES,
    SUPPORT_LEAVE_PT,
    Box,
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


def test_find_capture_dir_skips_when_explore_captures_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    fake_test_file = tmp_path / "tests" / "test_policies.py"
    fake_test_file.parent.mkdir(parents=True)
    monkeypatch.setattr(sys.modules[__name__], "__file__", str(fake_test_file))

    with pytest.raises(pytest.skip.Exception, match="explore_captures"):
        _find_capture_dir()

    (tmp_path / "explore_captures").mkdir()
    with pytest.raises(AssertionError, match="run_20261127_083507"):
        _find_capture_dir()


def test_synthetic_route_column_nodes_hp_and_priority(ocr_engine: OcrEngine):
    font_md = ImageFont.load_default(size=24)
    font_sm = ImageFont.load_default(size=20)

    # 1. Synthetic route screen with ▼SELECT▼ over right-middle column (~1120)
    # and 3 nodes (BATTLE selected, REST, SHOP) + squad HP strip (100%, 42%, 85%).
    img = Image.new("RGB", CANONICAL_SIZE, (16, 36, 92))
    draw = ImageDraw.Draw(img)
    draw.rectangle((1035, 92, 1205, 114), fill=(16, 36, 92))
    draw.text((1045, 90), "VSELECTV", fill=(250, 252, 255), font=font_md)
    # Draw decoy column on the left (x=550..850) and active column on right (x=965..1275)
    for y1, label in ((125, "RISKY_BATTLE"), (345, "EVENT"), (570, "BATTLE")):
        draw.rectangle((555, y1, 855, y1 + 190), fill=(45, 55, 70), outline=(120, 130, 145), width=2)
        draw.rectangle((560, y1, 740, y1 + 32), fill=(170, 175, 180))
        draw.text((566, y1 + 2), label, fill=(70, 80, 95), font=font_sm)

    for y1, label, selected in ((125, "BATTLE", True), (345, "REST", False), (570, "SHOP", False)):
        draw.rectangle((965, y1, 1275, y1 + 190), fill=(35, 115, 200), outline=(80, 200, 255), width=3)
        draw.rectangle((970, y1, 1135, y1 + 32), fill=(245, 250, 255))
        draw.text((976, y1 + 2), label, fill=(20, 100, 210), font=font_sm)
        if selected:
            draw.rounded_rectangle((1055, y1 + 85, 1185, y1 + 125), radius=15, fill=(20, 110, 230))
            draw.text((1075, y1 + 92), "SELECT", fill=(255, 255, 255), font=font_sm)

    # Bottom squad HP bar
    draw.rectangle((410, 880, 1180, 980), fill=(225, 232, 240))
    draw.text((495, 920), "100%", fill=(25, 25, 25), font=font_md)
    draw.text((645, 920), "42%", fill=(25, 25, 25), font=font_md)
    draw.text((795, 920), "85%", fill=(25, 25, 25), font=font_md)

    bgr = pil_to_bgr(img)
    x_min, x_max = find_active_route_column(bgr)
    center = (x_min + x_max) // 2
    assert 1060 <= center <= 1180

    nodes = detect_route_nodes(bgr, ocr_engine)
    assert [n.node_type for n in nodes] == ["BATTLE", "REST", "SHOP"]
    assert [n.is_selected for n in nodes] == [True, False, False]

    min_hp = read_lowest_squad_hp(bgr, ocr_engine)
    assert min_hp == 42

    cfg = RouteConfig()
    # Low HP (< 60) bumps REST ahead of SHOP
    chosen_low = choose_route_node(nodes, min_hp_pct=min_hp, cfg=cfg)
    assert chosen_low is not None and chosen_low.node_type == "REST"

    # Exactly equal to threshold (60 == 60) keeps normal priority (SHOP first)
    chosen_eq = choose_route_node(nodes, min_hp_pct=60, cfg=cfg)
    assert chosen_eq is not None and chosen_eq.node_type == "SHOP"

    # Empty nodes returns None
    assert choose_route_node([], min_hp_pct=10, cfg=cfg) is None

    # 2. Blue-glow-column-only fallback (no ▼SELECT▼ white header text) & scaled (1280, 675)
    glow_img = Image.new("RGB", CANONICAL_SIZE, (15, 25, 55))
    glow_draw = ImageDraw.Draw(glow_img)
    glow_draw.rectangle((540, 120, 860, 770), fill=(35, 165, 245))
    glow_bgr = pil_to_bgr(glow_img)
    gx_min, gx_max = find_active_route_column(glow_bgr)
    assert 620 <= (gx_min + gx_max) // 2 <= 780

    scaled_synth = cv2.resize(bgr, (1280, 675), interpolation=cv2.INTER_AREA)
    sc_min, sc_max = find_active_route_column(scaled_synth)
    assert 1060 <= (sc_min + sc_max) // 2 <= 1180
    assert [n.node_type for n in detect_route_nodes(scaled_synth, ocr_engine)] == [
        "BATTLE",
        "REST",
        "SHOP",
    ]


def test_synthetic_relic_event_shop_and_support(ocr_engine: OcrEngine):
    font_lg = ImageFont.load_default(size=28)
    font_md = ImageFont.load_default(size=22)

    # Synthetic SELECT_RELIC: body keyword match & fallback to card 0
    relic_img = Image.new("RGB", CANONICAL_SIZE, (20, 40, 95))
    r_draw = ImageDraw.Draw(relic_img)
    cards = [
        ("Iron Plate", "Increases DEF by 10%."),
        ("Spark Module", "Unleashes Explosion on skill."),
        ("Swift Boots", "Boosts speed."),
    ]
    for box, (title, body) in zip(RELIC_CARD_BOXES, cards):
        r_draw.rectangle((box.x1, box.y1, box.x2, box.y2), fill=(210, 225, 240))
        r_draw.text((box.x1 + 40, 210), title, fill=(20, 35, 75), font=font_lg)
        r_draw.rectangle((box.x1 + 15, 420, box.x2 - 15, 650), fill=(55, 62, 70))
        r_draw.text((box.x1 + 30, 450), body, fill=(245, 245, 245), font=font_md)
    relic_bgr = pil_to_bgr(relic_img)

    xy, desc = choose_relic_card(relic_bgr, ocr_engine, ["Explosion", "Swift Boots"])
    assert xy == RELIC_CARD_BOXES[1].center
    assert "Spark Module" in desc or "Explosion" in desc

    fb_xy, _ = choose_relic_card(relic_bgr, ocr_engine, ["NoSuchRelic"])
    assert fb_xy == RELIC_CARD_BOXES[0].center

    # Synthetic EVENT choice vs Next outcome
    ev_img = Image.new("RGB", CANONICAL_SIZE, (12, 12, 12))
    ev_draw = ImageDraw.Draw(ev_img)
    for box, text in zip(EVENT_CHOICE_BOXES, ("Accept Blessing", "Escape")):
        ev_draw.rectangle((box.x1, box.y1, box.x2, box.y2), fill=(235, 240, 245))
        ev_draw.text((box.x1 + 30, box.y1 + 22), text, fill=(35, 45, 60), font=font_lg)
    ev_bgr = pil_to_bgr(ev_img)
    ev_xy, ev_desc = choose_event_action(
        ev_bgr, ocr_engine, EventConfig(priority=["Escape", "Take Ore"])
    )
    assert ev_xy == EVENT_CHOICE_BOXES[1].center
    assert "Escape" in ev_desc

    # Unknown choice falls back to first choice bar
    unk_xy, _ = choose_event_action(
        ev_bgr, ocr_engine, EventConfig(priority=["Nonexistent"])
    )
    assert unk_xy == EVENT_CHOICE_BOXES[0].center

    # Outcome screen with bottom-right pink Next CTA
    out_img = Image.new("RGB", CANONICAL_SIZE, (12, 12, 12))
    out_draw = ImageDraw.Draw(out_img)
    out_draw.rectangle((1540, 875, 1835, 975), fill=(250, 70, 145))
    out_draw.text((1660, 910), "Next", fill=(255, 255, 255), font=font_lg)
    out_xy, out_desc = choose_event_action(pil_to_bgr(out_img), ocr_engine, EventConfig())
    assert out_xy == (1720, 935)
    assert "Next" in out_desc

    # Synthetic SHOP: exact budget boundary & disabled/non-pink card check
    shop_img = Image.new("RGB", CANONICAL_SIZE, (22, 48, 105))
    s_draw = ImageDraw.Draw(shop_img)
    # Card 0 already bought (disabled gray button), Card 2 priority "Life Core" cost 50
    for idx, box in enumerate(SHOP_CARD_BOXES):
        s_draw.rectangle((box.x1, box.y1, box.x2, box.y2), fill=(235, 240, 245))
        s_draw.rectangle((box.x1, box.y1, box.x2, box.y1 + 48), fill=(35, 165, 245))
        btn_fill = (80, 45, 55) if idx == 0 else (248, 82, 158)
        s_draw.rectangle((box.x1 + 415, box.y2 - 74, box.x2 - 12, box.y2 - 16), fill=btn_fill)
        s_draw.text((box.x1 + 440, box.y2 - 58), "Purchase", fill=(255, 255, 255), font=font_md)
    s_draw.text((SHOP_CARD_BOXES[0].x1 + 20, SHOP_CARD_BOXES[0].y1 + 10), "Vital Core", fill=(255, 255, 255), font=font_md)
    s_draw.text((SHOP_CARD_BOXES[0].x1 + 310, SHOP_CARD_BOXES[0].y2 - 58), "45", fill=(40, 40, 40), font=font_md)
    s_draw.text((SHOP_CARD_BOXES[2].x1 + 20, SHOP_CARD_BOXES[2].y1 + 10), "Life Core", fill=(255, 255, 255), font=font_md)
    s_draw.text((SHOP_CARD_BOXES[2].x1 + 310, SHOP_CARD_BOXES[2].y2 - 58), "50", fill=(40, 40, 40), font=font_md)
    s_draw.text((SHOP_CARD_BOXES[4].x1 + 20, SHOP_CARD_BOXES[4].y1 + 10), "Worm Crush", fill=(255, 255, 255), font=font_md)
    s_draw.text((SHOP_CARD_BOXES[4].x1 + 310, SHOP_CARD_BOXES[4].y2 - 58), "30", fill=(40, 40, 40), font=font_md)
    shop_bgr = pil_to_bgr(shop_img)

    shop_cfg = ShopConfig(enabled=True, min_ore_keep=100, priority_relics=["Vital Core", "Life Core"], buy_discounted=True)
    # Vital Core (card 0) has disabled button -> picks Life Core (card 2) at exact boundary ore=150 (100+50)
    buy_xy, buy_desc = choose_shop_action(shop_bgr, ocr_engine, ore=150, cfg=shop_cfg)
    assert buy_xy is not None
    c2 = SHOP_CARD_BOXES[2]
    assert c2.x1 + 400 <= buy_xy[0] <= c2.x2 and c2.y2 - 85 <= buy_xy[1] <= c2.y2
    assert "Life Core" in buy_desc

    # 1 below budget -> Leave
    leave_xy, _ = choose_shop_action(shop_bgr, ocr_engine, ore=149, cfg=shop_cfg)
    assert leave_xy == SUPPORT_LEAVE_PT

    # ore=None with no ore pill in synthetic image -> Leave
    none_xy, _ = choose_shop_action(shop_bgr, ocr_engine, ore=None, cfg=shop_cfg)
    assert none_xy == SUPPORT_LEAVE_PT

    # Synthetic SUPPORT_TYPE, SUPPORT_LIST, SELECT_HELPER, and invalid state
    stype_img = Image.new("RGB", CANONICAL_SIZE, (16, 40, 96))
    st_draw = ImageDraw.Draw(stype_img)
    for x1, label in ((645, "PHYSICAL TYPE"), (1020, "EN TYPE"), (1395, "AGILE TYPE")):
        st_draw.rectangle((x1, 365, x1 + 320, 705), fill=(215, 225, 238))
        st_draw.text((x1 + 20, 390), label, fill=(25, 45, 95), font=font_md)
    stype_bgr = pil_to_bgr(stype_img)
    assert choose_support_action(
        ScreenState.SUPPORT_TYPE, stype_bgr, ocr_engine, SupportConfig(enabled=False)
    )[0] == SUPPORT_LEAVE_PT
    st_def_xy, st_def_desc = choose_support_action(
        ScreenState.SUPPORT_TYPE,
        stype_bgr,
        ocr_engine,
        SupportConfig(enabled=True),
    )
    assert 645 <= st_def_xy[0] <= 965 and 365 <= st_def_xy[1] <= 705
    assert "PHYSICAL" in st_def_desc.upper()
    assert "matched 'Physical'" in st_def_desc
    st_xy, st_desc = choose_support_action(
        ScreenState.SUPPORT_TYPE,
        stype_bgr,
        ocr_engine,
        SupportConfig(enabled=True, type_priority=["Agile", "EN"]),
    )
    assert 1395 <= st_xy[0] <= 1715 and 365 <= st_xy[1] <= 705
    assert "AGILE" in st_desc.upper()

    slist_img = Image.new("RGB", CANONICAL_SIZE, (16, 40, 96))
    sl_draw = ImageDraw.Draw(slist_img)
    for (x1, y1), power in (((565, 145), "8,200"), ((1215, 145), "11,500")):
        sl_draw.rectangle((x1, y1, x1 + 630, y1 + 250), fill=(235, 240, 248))
        sl_draw.text((x1 + 335, y1 + 125), f"Power {power}", fill=(25, 25, 35), font=font_md)
        sl_draw.rectangle((x1 + 340, y1 + 175, x1 + 610, y1 + 240), fill=(248, 82, 158))
        sl_draw.text((x1 + 440, y1 + 190), "Join", fill=(255, 255, 255), font=font_md)
    slist_bgr = pil_to_bgr(slist_img)
    sl_xy, sl_desc = choose_support_action(
        ScreenState.SUPPORT_LIST, slist_bgr, ocr_engine, SupportConfig(enabled=True)
    )
    assert 1555 <= sl_xy[0] <= 1825 and 320 <= sl_xy[1] <= 386
    assert "11500" in sl_desc
    assert choose_support_action(
        ScreenState.SELECT_HELPER, slist_bgr, ocr_engine, SupportConfig(enabled=False)
    )[0] == (1702, 947)

    with pytest.raises(ValueError, match="Unsupported support state"):
        choose_support_action(ScreenState.COMBAT, shop_bgr, ocr_engine, SupportConfig(enabled=True))


def test_real_route_multi_column_and_hp_override(ocr_engine: OcrEngine):
    # frame_0063 (2/5): left-middle column, single BATTLE node (selected)
    f0063 = _load_frame("frame_0063")
    col63 = find_active_route_column(f0063)
    assert 660 <= (col63[0] + col63[1]) // 2 <= 740
    nodes63 = detect_route_nodes(f0063, ocr_engine)
    assert [n.node_type for n in nodes63] == ["BATTLE"]
    assert nodes63[0].is_selected is True
    assert read_lowest_squad_hp(f0063, ocr_engine) == 39

    # Scaled (1280, 675) input still yields canonical 1920x1013 coordinates
    scaled_63 = cv2.resize(f0063, (1280, 675), interpolation=cv2.INTER_AREA)
    col63_scaled = find_active_route_column(scaled_63)
    assert 660 <= (col63_scaled[0] + col63_scaled[1]) // 2 <= 740
    assert [n.node_type for n in detect_route_nodes(scaled_63, ocr_engine)] == ["BATTLE"]

    # frame_0102 (4/5): right-middle column, BOSS_BATTLE (selected)
    f0102 = _load_frame("frame_0102")
    col102 = find_active_route_column(f0102)
    assert 1090 <= (col102[0] + col102[1]) // 2 <= 1160
    nodes102 = detect_route_nodes(f0102, ocr_engine)
    assert [n.node_type for n in nodes102] == ["BOSS_BATTLE"]
    assert nodes102[0].is_selected is True

    # frame_0141 (1/5): left-middle column, 2 slots (top + bottom BATTLE)
    f0141 = _load_frame("frame_0141")
    col141 = find_active_route_column(f0141)
    assert 660 <= (col141[0] + col141[1]) // 2 <= 740
    nodes141 = detect_route_nodes(f0141, ocr_engine)
    assert [n.node_type for n in nodes141] == ["BATTLE", "BATTLE"]
    assert [n.is_selected for n in nodes141] == [True, False]

    # frame_0189 (3/5, note brief's "frame_0194" typo): [BATTLE, REST, BATTLE], lowest HP=24
    f0189 = _load_frame("frame_0189")
    col189 = find_active_route_column(f0189)
    assert 660 <= (col189[0] + col189[1]) // 2 <= 740
    nodes189 = detect_route_nodes(f0189, ocr_engine)
    assert [n.node_type for n in nodes189] == ["BATTLE", "REST", "BATTLE"]
    assert [n.is_selected for n in nodes189] == [False, True, False]
    hp189 = read_lowest_squad_hp(f0189, ocr_engine)
    assert hp189 == 24

    # Low HP (24 < 60) picks REST even when BATTLE is prioritized first
    rest_chosen = choose_route_node(
        nodes189, hp189, RouteConfig(priority=["BATTLE", "REST"], rest_hp_threshold=60)
    )
    assert rest_chosen is not None and rest_chosen.node_type == "REST"

    # Healthy HP (85 >= 60) picks BATTLE when BATTLE precedes REST
    battle_chosen = choose_route_node(
        nodes189, 85, RouteConfig(priority=["BATTLE", "REST"], rest_hp_threshold=60)
    )
    assert battle_chosen is not None and battle_chosen.node_type == "BATTLE"

    # frame_0316 (6/10, forest theme): [BATTLE, BATTLE, SHOP]
    f0316 = _load_frame("frame_0316")
    col316 = find_active_route_column(f0316)
    assert 660 <= (col316[0] + col316[1]) // 2 <= 740
    nodes316 = detect_route_nodes(f0316, ocr_engine)
    assert [n.node_type for n in nodes316] == ["BATTLE", "BATTLE", "SHOP"]
    assert read_lowest_squad_hp(f0316, ocr_engine) == 28
    shop_chosen = choose_route_node(
        nodes316,
        28,
        RouteConfig(priority=["SHOP", "REST", "EVENT", "BATTLE"], rest_hp_threshold=60),
    )
    assert shop_chosen is not None and shop_chosen.node_type == "SHOP"


def test_real_relic_event_shop_and_support(ocr_engine: OcrEngine):
    # Relic selection on frame_0034
    f0034 = _load_frame("frame_0034")
    xy_ds, desc_ds = choose_relic_card(
        f0034, ocr_engine, ["Double Strike", "Explosion", "Boost Gear", "Reflect"]
    )
    assert xy_ds == RELIC_CARD_BOXES[2].center
    assert "Double Strike" in desc_ds

    xy_fb, desc_fb = choose_relic_card(f0034, ocr_engine, ["Nonexistent Relic"])
    assert xy_fb == RELIC_CARD_BOXES[0].center
    assert "Reflect" in desc_fb

    # Event choice on frame_0240 and Next outcome on frame_0243
    f0240 = _load_frame("frame_0240")
    xy_ore, desc_ore = choose_event_action(
        f0240, ocr_engine, EventConfig(priority=["Take Ore", "Escape"])
    )
    assert xy_ore == EVENT_CHOICE_BOXES[0].center
    assert "Take Ore" in desc_ore

    xy_esc, desc_esc = choose_event_action(
        f0240, ocr_engine, EventConfig(priority=["Escape", "Take Ore"])
    )
    assert xy_esc == EVENT_CHOICE_BOXES[1].center
    assert "Escape" in desc_esc

    f0243 = _load_frame("frame_0243")
    xy_next, desc_next = choose_event_action(f0243, ocr_engine, EventConfig())
    assert xy_next == (1720, 935)
    assert "Next" in desc_next

    # Shop on frame_0292 (ore=209; Vital Core is card 3 at 45 Ore, 25%OFF)
    f0292 = _load_frame("frame_0292")
    shop_cfg = ShopConfig(
        enabled=True, min_ore_keep=100, priority_relics=["Vital Core", "Life Core"], buy_discounted=True
    )
    xy_vc, desc_vc = choose_shop_action(f0292, ocr_engine, ore=209, cfg=shop_cfg)
    assert xy_vc is not None
    vc_box = SHOP_CARD_BOXES[3]
    assert vc_box.x1 + 400 <= xy_vc[0] <= vc_box.x2 and vc_box.y2 - 85 <= xy_vc[1] <= vc_box.y2
    assert "Vital Core" in desc_vc

    # Discounted fallback when priority_relics is unaffordable or empty (buys 45 Ore Vital Core)
    xy_disc, desc_disc = choose_shop_action(
        f0292,
        ocr_engine,
        ore=209,
        cfg=ShopConfig(
            enabled=True, min_ore_keep=100, priority_relics=["Absolute Force"], buy_discounted=True
        ),
    )
    assert xy_disc is not None and xy_disc != SUPPORT_LEAVE_PT
    assert "discount" in desc_disc.lower() or "45" in desc_disc or "80" in desc_disc

    # Out of budget (120 < 45 + 100) or disabled -> Leave (1760, 930)
    xy_poor, _ = choose_shop_action(f0292, ocr_engine, ore=120, cfg=shop_cfg)
    assert xy_poor == SUPPORT_LEAVE_PT
    xy_off, _ = choose_shop_action(
        f0292, ocr_engine, ore=209, cfg=ShopConfig(enabled=False)
    )
    assert xy_off == SUPPORT_LEAVE_PT

    # Support sequence across frame_0281, frame_0282, frame_0284
    f0281 = _load_frame("frame_0281")
    f0282 = _load_frame("frame_0282")
    f0284 = _load_frame("frame_0284")

    disabled_cfg = SupportConfig(enabled=False)
    assert choose_support_action(ScreenState.SUPPORT_TYPE, f0281, ocr_engine, disabled_cfg)[0] == SUPPORT_LEAVE_PT
    assert choose_support_action(ScreenState.SUPPORT_LIST, f0282, ocr_engine, disabled_cfg)[0] == SUPPORT_LEAVE_PT

    en_cfg = SupportConfig(enabled=True, type_priority=["EN", "Agile", "Physical"])
    xy_type, desc_type = choose_support_action(ScreenState.SUPPORT_TYPE, f0281, ocr_engine, en_cfg)
    assert 1020 <= xy_type[0] <= 1340 and 365 <= xy_type[1] <= 705
    assert "EN" in desc_type.upper()

    default_support_cfg = SupportConfig(enabled=True)
    assert default_support_cfg.type_priority == ["Physical", "EN", "Agile"]
    xy_def_type, desc_def_type = choose_support_action(
        ScreenState.SUPPORT_TYPE, f0281, ocr_engine, default_support_cfg
    )
    assert 645 <= xy_def_type[0] <= 965 and 365 <= xy_def_type[1] <= 705
    assert "PHYSICAL" in desc_def_type.upper()
    assert "matched 'Physical'" in desc_def_type

    xy_join, desc_join = choose_support_action(ScreenState.SUPPORT_LIST, f0282, ocr_engine, en_cfg)
    assert 900 <= xy_join[0] <= 1190 and 580 <= xy_join[1] <= 655
    assert "Join" in desc_join and "10062" in desc_join

    xy_ok, desc_ok = choose_support_action(ScreenState.SELECT_HELPER, f0284, ocr_engine, en_cfg)
    assert xy_ok == (1702, 947)
    assert "OK" in desc_ok


def test_disabled_event_and_support_list_buttons_skipped(ocr_engine: OcrEngine):
    font_lg = ImageFont.load_default(size=28)
    font_md = ImageFont.load_default(size=22)

    # 1. EVENT: box 0 has disabled maroon fill with readable OCR text ("Take Ore"),
    #    box 1 has active white fill ("Escape") -> must pick box 1 despite priority order.
    ev_img = Image.new("RGB", CANONICAL_SIZE, (12, 12, 12))
    ev_draw = ImageDraw.Draw(ev_img)
    ev_draw.rectangle(
        (EVENT_CHOICE_BOXES[0].x1, EVENT_CHOICE_BOXES[0].y1, EVENT_CHOICE_BOXES[0].x2, EVENT_CHOICE_BOXES[0].y2),
        fill=(95, 45, 65),
    )
    ev_draw.text((EVENT_CHOICE_BOXES[0].x1 + 30, EVENT_CHOICE_BOXES[0].y1 + 22), "Take Ore", fill=(180, 170, 175), font=font_lg)
    ev_draw.rectangle(
        (EVENT_CHOICE_BOXES[1].x1, EVENT_CHOICE_BOXES[1].y1, EVENT_CHOICE_BOXES[1].x2, EVENT_CHOICE_BOXES[1].y2),
        fill=(235, 240, 245),
    )
    ev_draw.text((EVENT_CHOICE_BOXES[1].x1 + 30, EVENT_CHOICE_BOXES[1].y1 + 22), "Escape", fill=(35, 45, 60), font=font_lg)
    ev_xy, ev_desc = choose_event_action(
        pil_to_bgr(ev_img), ocr_engine, EventConfig(priority=["Take Ore", "Escape"])
    )
    assert ev_xy == EVENT_CHOICE_BOXES[1].center
    assert "Escape" in ev_desc

    # All EVENT choice boxes disabled -> falls back to EVENT_CHOICE_BOXES[0]
    ev_all_disabled = Image.new("RGB", CANONICAL_SIZE, (12, 12, 12))
    ev_all_draw = ImageDraw.Draw(ev_all_disabled)
    for box, text in zip(EVENT_CHOICE_BOXES, ("Take Ore", "Escape")):
        ev_all_draw.rectangle((box.x1, box.y1, box.x2, box.y2), fill=(95, 45, 65))
        ev_all_draw.text((box.x1 + 30, box.y1 + 22), text, fill=(180, 170, 175), font=font_lg)
    fb_ev_xy, fb_ev_desc = choose_event_action(
        pil_to_bgr(ev_all_disabled), ocr_engine, EventConfig(priority=["Escape", "Take Ore"])
    )
    assert fb_ev_xy == EVENT_CHOICE_BOXES[0].center
    assert "fallback" in fb_ev_desc.lower()

    # 2. SUPPORT_LIST: slot 0 has higher Power (15,000) + "Join" text on a disabled button,
    #    slot 1 has lower Power (8,200) + pink Join button -> must skip slot 0 and pick slot 1.
    sl_img = Image.new("RGB", CANONICAL_SIZE, (16, 40, 96))
    sl_draw = ImageDraw.Draw(sl_img)
    cards = [
        ((565, 145), "15,000", (95, 45, 65)),
        ((1215, 145), "8,200", (248, 82, 158)),
    ]
    for (x1, y1), power, btn_fill in cards:
        sl_draw.rectangle((x1, y1, x1 + 630, y1 + 250), fill=(235, 240, 248))
        sl_draw.text((x1 + 335, y1 + 125), f"Power {power}", fill=(25, 25, 35), font=font_md)
        sl_draw.rectangle((x1 + 340, y1 + 175, x1 + 610, y1 + 240), fill=btn_fill)
        sl_draw.text((x1 + 440, y1 + 190), "Join", fill=(255, 255, 255), font=font_md)

    sl_xy, sl_desc = choose_support_action(
        ScreenState.SUPPORT_LIST, pil_to_bgr(sl_img), ocr_engine, SupportConfig(enabled=True)
    )
    assert 1555 <= sl_xy[0] <= 1825 and 320 <= sl_xy[1] <= 386
    assert "8200" in sl_desc

    # All SUPPORT_LIST slots disabled -> returns Leave
    sl_all_disabled = Image.new("RGB", CANONICAL_SIZE, (16, 40, 96))
    sl_all_draw = ImageDraw.Draw(sl_all_disabled)
    for (x1, y1), power in (((565, 145), "15,000"), ((1215, 145), "8,200")):
        sl_all_draw.rectangle((x1, y1, x1 + 630, y1 + 250), fill=(235, 240, 248))
        sl_all_draw.text((x1 + 335, y1 + 125), f"Power {power}", fill=(25, 25, 35), font=font_md)
        sl_all_draw.rectangle((x1 + 340, y1 + 175, x1 + 610, y1 + 240), fill=(95, 45, 65))
        sl_all_draw.text((x1 + 440, y1 + 190), "Join", fill=(180, 170, 175), font=font_md)

    leave_xy, leave_desc = choose_support_action(
        ScreenState.SUPPORT_LIST, pil_to_bgr(sl_all_disabled), ocr_engine, SupportConfig(enabled=True)
    )
    assert leave_xy == SUPPORT_LEAVE_PT
    assert "Leave" in leave_desc


def test_choose_route_option_from_memory_priority_risk_and_tie_break() -> None:
    cfg = RouteConfig(
        priority=["SHOP", "DISASTER_BATTLE", "RISKY_BATTLE", "BATTLE", "REST"],
        rest_hp_threshold=35,
        smart_risk_routing=True,
        risky_battle_min_hp=65,
    )

    # 1. Standard priority order: SHOP > BATTLE
    opts_shop = [
        {"option_id": 1, "type": "Battle", "ore_amount": 100},
        {"option_id": 2, "type": "Shop", "ore_amount": 0},
    ]
    chosen, ntype, bonus = choose_route_option_from_memory(opts_shop, 90, cfg)
    assert chosen is opts_shop[1]
    assert ntype == "SHOP"
    assert bonus == 0.0

    # 2. REST emergency override when min_hp < rest_hp_threshold
    opts_rest = [
        {"option_id": 1, "type": "Shop", "ore_amount": 50},
        {"option_id": 2, "type": "Rest", "ore_amount": 0},
    ]
    chosen_rest, ntype_rest, _ = choose_route_option_from_memory(opts_rest, 25, cfg)
    assert chosen_rest is opts_rest[1]
    assert ntype_rest == "REST"

    # 3. Smart risk routing demotes DISASTER_BATTLE + RISKY_BATTLE when low HP / high risk
    opts_risk = [
        {"option_id": 1, "type": "DisasterBattle", "ore_amount": 120},
        {"option_id": 2, "type": "RiskyBattle", "ore_amount": 90},
        {"option_id": 3, "type": "Battle", "ore_amount": 20},
    ]
    chosen_safe, ntype_safe, _ = choose_route_option_from_memory(
        opts_risk, 50, cfg, avg_hp_pct=45
    )
    assert chosen_safe is opts_risk[2]
    assert ntype_safe == "BATTLE"

    # 4. Tie-breaking between equal-priority BATTLE cards via relic priority & ore_amount
    opts_tie_relic = [
        {
            "option_id": 1,
            "type": "Battle",
            "ore_amount": 40,
            "rewards": [{"relic_master_id": 1, "name": "Iron Plate", "rarity": "R"}],
            "is_selected": True,
        },
        {
            "option_id": 2,
            "type": "Battle",
            "ore_amount": 40,
            "rewards": [{"relic_master_id": 2, "name": "Double Strike", "rarity": "SSR"}],
            "is_selected": False,
        },
    ]
    chosen_relic, ntype_relic, bonus_relic = choose_route_option_from_memory(
        opts_tie_relic, 95, cfg, relic_priority=["Double Strike"]
    )
    assert chosen_relic is opts_tie_relic[1]
    assert ntype_relic == "BATTLE"
    assert bonus_relic > 0.0

    opts_tie_ore = [
        {"option_id": 1, "type": "Battle", "ore_amount": 15},
        {"option_id": 2, "type": "Battle", "ore_amount": 95},
    ]
    chosen_ore, ntype_ore, bonus_ore = choose_route_option_from_memory(opts_tie_ore, 95, cfg)
    assert chosen_ore is opts_tie_ore[1]
    assert ntype_ore == "BATTLE"
    assert bonus_ore > 0.0

    # 5. Fallback card_name & empty list handling
    opts_card_fb = [{"option_id": 1, "type": "Select", "card_name": "Workshop"}]
    chosen_fb, ntype_fb, _ = choose_route_option_from_memory(opts_card_fb, 95, cfg)
    assert chosen_fb is opts_card_fb[0]
    assert ntype_fb == "WORKSHOP"
    assert choose_route_option_from_memory([], 95, cfg) == (None, None, 0.0)
