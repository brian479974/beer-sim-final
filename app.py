import streamlit as st
import pandas as pd
import json
from beer_game import BeerGame, Settings

# ---- Early bootstrap (safe on first load) ----
if "settings" not in st.session_state:
    st.session_state.settings = Settings()
S = st.session_state.settings
if "game" not in st.session_state:
    st.session_state.game = BeerGame(S)
game = st.session_state.game
# ---------------------------------------------

import os
from room_store import load as room_load, save as room_save

def default_room_state(S):
    return {
        "phase": "receive",   # receive -> ship -> order
        "week": 1,
        "players": {},        # role -> {"name": str, "ready": bool, "order": int}
        "host": None,
        "settings": S.__dict__,
        "orders_buffer": {"retailer": None, "wholesaler": None, "distributor": None}
    }


st.set_page_config(page_title="IRON-HUD Beer Game (Player=配銷商)", page_icon="🍺", layout="wide")

CSS = """
<style>
html, body, [data-testid="stSidebar"] * { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace; }
.hud-card { border: 1px solid rgba(34,211,238,.35); border-radius: 16px; padding: 16px;
    background: radial-gradient(1200px 500px at 0% -10%, rgba(8,47,73,.35), transparent 60%),
                linear-gradient(180deg, rgba(2,6,23,.8), rgba(2,6,23,.5));
    box-shadow: inset 0 0 40px rgba(34,211,238,.12); position: relative; overflow: hidden; }
.hud-title { color: #67e8f9; letter-spacing: .2em; font-weight: 700; font-size: .8rem; text-transform: uppercase; text-shadow: 0 0 8px rgba(34,211,238,.5); }
.scanlines::before { content: ""; position: absolute; inset: 0; pointer-events: none;
    background: repeating-linear-gradient(to bottom, rgba(255,255,255,.15), rgba(255,255,255,.15) 1px, transparent 1px, transparent 3px);
    mix-blend-mode: overlay; opacity: .06; }
.badge { display:inline-block; padding:2px 8px; border-radius:9999px; border:1px solid rgba(34,211,238,.35); color:#a5f3fc; font-size:.7rem; margin-right:6px;}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

def clamp_i(v, lo, hi, default):
    try:
        if v is None: v = default
        v = int(v)
    except Exception:
        v = int(default)
    return max(lo, min(hi, v))

if "settings" not in st.session_state:
    # Safe default init; UI controls will override via 「套用並重置」
    st.session_state.settings = Settings()

# Bind S for convenience
S = st.session_state.settings
# Ensure a game exists for first load
if "game" not in st.session_state:
    st.session_state.game = BeerGame(S)
game = st.session_state.game

with st.sidebar:
    # --- Role map & safe default index ---
    role_map = {
        '零售商 Retailer': 'retailer',
        '代理商/經銷商 Wholesaler': 'wholesaler',
        '配銷商 Distributor': 'distributor'
    }
    role_labels = list(role_map.keys())
    role_values = list(role_map.values())
    default_role = getattr(S, 'player_role', 'wholesaler')
    default_index = role_values.index(default_role) if default_role in role_values else 1

    st.subheader('多人房間/可選')
    room_code = st.text_input('房間代碼 (留空則單人)', value=st.session_state.get('room_code',''))
    player_name = st.text_input('你的暱稱', value=st.session_state.get('player_name',''))
    is_host = st.checkbox('我是主持人/Host', value=st.session_state.get('is_host', False))
    if st.button('加入/更新房間'):
        st.session_state['room_code'] = room_code.strip()
        st.session_state['player_name'] = player_name.strip()
        st.session_state['is_host'] = is_host
        st.rerun()


    st.subheader("全域參數 & 角色")
    st.subheader("全域參數 & 角色")
    role_map = {"零售商 Retailer":"retailer", "代理商/經銷商 Wholesaler":"wholesaler", "配銷商 Distributor":"distributor"}
    role_labels = list(role_map.keys())
    role_values = list(role_map.values())
    default_role = getattr(S, 'player_role', 'wholesaler')
    default_index = role_values.index(default_role) if default_role in role_values else 1
    role_label = st.selectbox('玩家角色', role_labels, index=default_index)
    player_role = role_map.get(role_label, default_role)
    weeks = st.number_input("週數", min_value=4, max_value=120, value=clamp_i(getattr(S, "weeks", 24), 4, 120, 24), step=1)
    ship_delay = st.number_input("出貨延遲(基準)", min_value=0, max_value=6, value=clamp_i(getattr(S, "shipping_delay", 2), 0, 6, 2), step=1)
    lead = st.number_input("工廠前置(基準)", min_value=0, max_value=8, value=clamp_i(getattr(S, "production_lead", 2), 0, 8, 2), step=1)
    a = st.slider("AI α", 0.05, 0.95, float(getattr(S, "ai_alpha", 0.3)), 0.05)
    safety = st.slider("AI 安全週數", 0.0, 4.0, float(getattr(S, "ai_safety_weeks", 1.0)), 0.1)
    seed = st.number_input("亂數種子", min_value=0, max_value=10_000_000, value=clamp_i(getattr(S, "seed", 12345), 0, 10_000_000, 12345), step=1)
    bot_noise = st.slider("Bot 亂數幅度 (±%)", 0, 50, int(getattr(S, "bot_noise", 0.15)*100), 5) / 100.0

    st.markdown("---")
    st.subheader("需求模板")
    mode = st.selectbox("模式", ["constant","step","seasonal","randwalk"], index=["constant","step","seasonal","randwalk"].index(getattr(S,"demand_mode","step")) if hasattr(S,"demand_mode") else 1)
    dparams = dict(getattr(S, "demand_params", {}))
    if mode == "constant":
        lam = st.number_input("λ (固定)", min_value=0.1, max_value=50.0, value=float(dparams.get("lam", 6.0)), step=0.1)
        dparams = {"lam": lam}
    elif mode == "step":
        lam1 = st.number_input("λ1", min_value=0.1, max_value=50.0, value=float(dparams.get("lam1", 4.0)), step=0.1)
        lam2 = st.number_input("λ2", min_value=0.1, max_value=50.0, value=float(dparams.get("lam2", 8.0)), step=0.1)
        step_week = st.number_input("切換週 (第幾週起用 λ2)", min_value=2, max_value=120, value=clamp_i(int(dparams.get("step_week",5)),2,120,5), step=1)
        dparams = {"lam1":lam1,"lam2":lam2,"step_week":int(step_week)}
    elif mode == "seasonal":
        base = st.number_input("基礎 λ", min_value=0.1, max_value=50.0, value=float(dparams.get("base", 6.0)), step=0.1)
        amp = st.number_input("振幅", min_value=0.0, max_value=50.0, value=float(dparams.get("amp", 2.0)), step=0.1)
        period = st.number_input("週期", min_value=2, max_value=52, value=clamp_i(int(dparams.get("period", 6)),2,52,6), step=1)
        dparams = {"base":base, "amp":amp, "period":int(period)}
    else:
        base = st.number_input("基礎 λ", min_value=0.1, max_value=50.0, value=float(dparams.get("base", 6.0)), step=0.1)
        drift = st.number_input("趨勢(每週)", min_value=-2.0, max_value=2.0, value=float(dparams.get("drift", 0.0)), step=0.1)
        vol = st.number_input("隨機波動σ", min_value=0.0, max_value=5.0, value=float(dparams.get("vol", 0.5)), step=0.1)
        dparams = {"base":base, "drift":drift, "vol":vol}

    st.markdown("---")
    st.subheader("事件卡（YAML/JSON）")
    default_events = [
        {"week":6, "type":"shipping_delay_delta", "value":1, "duration":3, "title":"港口擁塞"},
        {"week":10, "type":"demand_multiplier", "value":1.5, "duration":1, "title":"社群謠言：搶購潮"}
    ]
    txt = st.text_area("貼上 YAML 或 JSON；空白則套用預設兩張卡。", value=json.dumps(default_events, ensure_ascii=False, indent=2), height=160)
    events = []
    if txt.strip():
        try:
            import yaml
            events = yaml.safe_load(txt)
            if not isinstance(events, list): events = default_events
        except Exception:
            try:
                events = json.loads(txt)
                if not isinstance(events, list): events = default_events
            except Exception:
                events = default_events
    else:
        events = default_events

    
if st.button("套用並重置", type="primary", use_container_width=True):
    st.session_state.settings = Settings(
        player_role=str(player_role), bot_noise=float(bot_noise),
        weeks=int(weeks), shipping_delay=int(ship_delay), production_lead=int(lead),
        holding_cost=float(S.holding_cost), backlog_cost=float(S.backlog_cost),
        ai_alpha=float(a), ai_safety_weeks=float(safety), seed=int(seed),
        demand_mode=str(mode), demand_params=dict(dparams), events=list(events),
        r_onhand=int(getattr(S,"r_onhand",12)), r_backlog=int(getattr(S,"r_backlog",0)), r_pipe0=int(getattr(S,"r_pipe0",0)),
        w_onhand=int(getattr(S,"w_onhand",12)), w_pipe0=int(getattr(S,"w_pipe0",0)), w_backlog=int(getattr(S,"w_backlog",0)),
        d_onhand=int(getattr(S,"d_onhand",12)), d_pipe0=int(getattr(S,"d_pipe0",0)), d_backlog=int(getattr(S,"d_backlog",0)),
        f_onhand=int(getattr(S,'f_onhand',0)), f_wip0=int(getattr(S,'f_wip0',0)),
        info_delay=int(getattr(S,'info_delay',1)),
        price_per_unit=float(getattr(S,'price_per_unit',1.0))
    )
    st.session_state.game = BeerGame(st.session_state.settings)
    st.success("已套用！")
    st.rerun()# Metrics
colTop = st.columns(3)
metrics = game.state_dict().get("metrics", {})
with colTop[0]:
    st.markdown('<div class="hud-card scanlines">', unsafe_allow_html=True)
    st.markdown('<div class="hud-title">服務水準 · Fill Rate</div>', unsafe_allow_html=True)
    st.metric("Fill Rate", f"{metrics.get('fill_rate', 1.0)*100:.1f}%")
    st.markdown('</div>', unsafe_allow_html=True)
with colTop[1]:
    st.markdown('<div class="hud-card scanlines">', unsafe_allow_html=True)
    st.markdown('<div class="hud-title">牛鞭指數 · Bullwhip</div>', unsafe_allow_html=True)
    st.caption("= 變異(該階級訂單)/變異(顧客需求)")
    st.write(f"Wholesale: {metrics.get('bullwhip_wholesale'):.2f}" if metrics.get('bullwhip_wholesale') is not None else "Wholesale: N/A")
    st.write(f"Distribution: {metrics.get('bullwhip_distribution'):.2f}" if metrics.get('bullwhip_distribution') is not None else "Distribution: N/A")
    st.write(f"Factory: {metrics.get('bullwhip_factory'):.2f}" if metrics.get('bullwhip_factory') is not None else "Factory: N/A")
    st.markdown('</div>', unsafe_allow_html=True)
with colTop[2]:
    st.markdown('<div class="hud-card scanlines">', unsafe_allow_html=True)
    st.markdown('<div class="hud-title">收益 · Revenue (Retail)</div>', unsafe_allow_html=True)
    st.metric('Revenue Σ', f"{game.state_dict().get('revenue',0):.2f}")
    st.markdown('</div>', unsafe_allow_html=True)

    st.markdown('<div class="hud-card scanlines">', unsafe_allow_html=True)
    st.markdown('<div class="hud-title">事件卡 · Active</div>', unsafe_allow_html=True)
    active = game.state_dict().get("active_effects", [])
    if not active:
        st.write("目前無事件")
    else:
        for e in active:
            st.markdown(f"<span class='badge'>{e.get('title') or e.get('type')}</span>剩餘至第 {e.get('expire')} 週", unsafe_allow_html=True)
    st.markdown('</div>', unsafe_allow_html=True)

# Control
colA, colB = st.columns([2,3], gap="large")
with colA:
    st.markdown('<div class="hud-card scanlines">', unsafe_allow_html=True)
    st.markdown('<div class="hud-title">控制面板 · 你的下單</div>', unsafe_allow_html=True)
    state = game.state_dict()
    eff_ship = state["log"][-1]["eff_ship_delay"] if state["log"] else state["settings"]["shipping_delay"]
    role = state["settings"].get("player_role","wholesaler")
    stage = {"retailer": game.retailer, "wholesaler": game.wholesaler, "distributor": game.distributor}[role]
    last_obs = 0
    if role == "wholesaler":
        last_obs = state["orders"]["rw"][-1] if state["orders"]["rw"] else 0
    elif role == "distributor":
        last_obs = state["orders"]["wd"][-1] if state["orders"]["wd"] else 0
    else:
        last_obs = state["log"][-1]["cust_demand"] if state["log"] else 4
    ai = game.ai_suggest(stage, eff_ship + 1.0, fallback_rate=last_obs if last_obs>0 else None)
    c1, c2 = st.columns(2)
    with c1:
        st.metric("AI 建議下單量", int(ai["suggestion"]), help=f"預測={ai['forecast']:.2f}；目標IP={ai['target']:.2f}；目前IP={ai['ip']}")
    with c2:
        st.toggle("自動採用 AI", key="ai_accept")
    order = st.number_input("你的本週下單量（空白=採用 AI）", min_value=0, max_value=5000, value=None, step=1, placeholder=str(int(ai["suggestion"])))
    c = st.columns(3)
    go = c[0].button("Next", use_container_width=True)
    export = c[1].button("Export CSV", use_container_width=True)
    reset = c[2].button("Reset", use_container_width=True)
    if reset:
        game.reset()
        st.rerun()
    if go:
        player_order = int(order) if order is not None else int(ai["suggestion"])
        game.step(player_order=player_order)
        st.rerun()
    if export:
        df = pd.DataFrame(game.state_dict()["log"])
        st.download_button("下載紀錄 CSV", data=df.to_csv(index=False).encode("utf-8-sig"),
                           file_name="beer_game_log.csv", mime="text/csv", use_container_width=True)
    st.markdown('</div>', unsafe_allow_html=True)

# Panels
with colB:
    st.markdown('<div class="hud-card scanlines">', unsafe_allow_html=True)
    st.markdown('<div class="hud-title">零售商 · RETAIL</div>', unsafe_allow_html=True)
    r = game.retailer; costs = game.state_dict()["costs"]
    r1, r2, r3, r4 = st.columns(4)
    r1.metric("On-Hand", r.on_hand)
    r2.metric("Backlog", r.backlog, delta_color="inverse")
    r3.metric("持有成本Σ", f"{costs['retail_holding_cum']:.1f}")
    r4.metric("缺貨成本Σ", f"{costs['retail_backlog_cum']:.1f}")
    st.progress(min(1.0, (r.on_hand / (r.on_hand + 10)) if (r.on_hand + 10) else 0.0))
    st.markdown('</div>', unsafe_allow_html=True)

    st.markdown('<div class="hud-card scanlines">', unsafe_allow_html=True)
    st.markdown('<div class="hud-title">經銷商 · WHOLESALE（代理商）</div>', unsafe_allow_html=True)
    w = game.wholesaler
    w1, w2, w3 = st.columns(3)
    w1.metric("On-Hand", w.on_hand)
    w2.metric("Backlog", getattr(w, "backlog", 0))
    w3.metric("Pipeline Σ", sum(w.pipeline))
    st.markdown('</div>', unsafe_allow_html=True)

    st.markdown('<div class="hud-card scanlines">', unsafe_allow_html=True)
    st.markdown('<div class="hud-title">配銷商 · DISTRIBUTION</div>', unsafe_allow_html=True)
    d = game.distributor
    d1, d2, d3 = st.columns(3)
    d1.metric("On-Hand", d.on_hand)
    d2.metric("Backlog", getattr(d, "backlog", 0))
    d3.metric("Pipeline Σ", sum(d.pipeline))
    st.markdown('</div>', unsafe_allow_html=True)

    st.markdown('<div class="hud-card scanlines">', unsafe_allow_html=True)
    st.markdown('<div class="hud-title">工廠 · FACTORY</div>', unsafe_allow_html=True)
    f = game.factory
    f1, f2, f3 = st.columns(3)
    f1.metric("On-Hand", f.on_hand)
    f2.metric("Pending", sum(f.wip))
    f3.metric("WIP Σ", sum(f.wip))
    st.markdown('</div>', unsafe_allow_html=True)

st.markdown('<div class="hud-card scanlines">', unsafe_allow_html=True)
st.markdown('<div class="hud-title">趨勢圖 · TRENDS</div>', unsafe_allow_html=True)
state = game.state_dict()
log = pd.DataFrame(state["log"])
if len(log) >= 1:
    log["ip"] = log["retail_on_hand"] + log["retail_pipeline"] - log["retail_backlog"]
    t1, t2 = st.columns(2)
    t1.line_chart(log.set_index("week")[["cust_demand","ship_to_cust","player_order","order_w","order_d"]], height=280)
    t2.line_chart(log.set_index("week")[["retail_on_hand","retail_backlog","ip"]], height=280)
st.markdown('</div>', unsafe_allow_html=True)

st.caption("側邊選『玩家角色=代理商』即可滿足你的需求：其他角色的訂單由系統自動（AI+亂數）生成。")