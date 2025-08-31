from dataclasses import dataclass, field, asdict
from typing import List, Dict, Tuple, Optional
import math, random

@dataclass
class Settings:
    weeks: int = 24
    info_delay: int = 1
    price_per_unit: float = 1.0
    shipping_delay: int = 2
    production_lead: int = 2
    holding_cost: float = 0.5
    backlog_cost: float = 1.0
    ai_alpha: float = 0.3
    ai_safety_weeks: float = 1.0
    seed: int = 12345

    # Demand template
    demand_mode: str = "step"        # 'constant' | 'step' | 'seasonal' | 'randwalk'
    demand_params: Dict[str, float] = field(default_factory=lambda: {"lam1":4, "lam2":8, "step_week":5})
    # Event cards
    events: List[Dict] = field(default_factory=list)

    # Player & bots
    player_role: str = "distributor"  # 'retailer' | 'wholesaler' | 'distributor'
    bot_noise: float = 0.15           # multiplicative noise for bots (±%)

    # Initials
    r_onhand: int = 12
    r_backlog: int = 0
    r_pipe0: int = 0

    w_onhand: int = 12
    w_pipe0: int = 0
    w_backlog: int = 0

    d_onhand: int = 12
    d_pipe0: int = 0
    d_backlog: int = 0

    f_onhand: int = 0
    f_wip0: int = 0

@dataclass
class Stage:
    name: str
    on_hand: int = 12
    backlog: int = 0
    pipeline: List[int] = field(default_factory=list)

@dataclass
class Factory:
    on_hand: int = 0
    wip: List[int] = field(default_factory=list)

@dataclass
class LogRow:
    week: int
    cust_demand: int
    ship_to_cust: int
    player_order: int
    arrive_r: int
    arrive_w: int
    arrive_d: int
    factory_complete: int
    ship_f2d: int
    ship_d2w: int
    ship_w2r: int
    retail_on_hand: int
    retail_backlog: int
    retail_pipeline: int
    retail_hold_cum: float
    retail_backlog_cum: float
    wholesale_on_hand: int
    wholesale_backlog: int
    distributor_on_hand: int
    distributor_backlog: int
    f_on_hand: int
    obs_w: int
    obs_d: int
    obs_f: int
    order_w: int
    order_d: int
    eff_ship_delay: int
    eff_prod_lead: int
    demand_mult: float
    player_role: str

class BeerGame:
    """
    True Beer Game weekly sequence:
      1) Arrivals: move pipeline[-1] into on_hand for all stages; factory completes WIP.
      2) Receive orders: Retailer gets external demand (current week); W/D receive last week's downstream order (info delay = 1 week).
      3) Ship upstream->downstream against backlog; shipments enter downstream pipeline[0] with shipping delay.
      4) Costs: holding (on_hand) + backlog (backlog) for all stages.
      5) Place new orders to upstream (player decides; bots use base-stock with noise).
    """
    def __init__(self, settings: Settings):
        self.S = settings
        self.week = 1

        # Stages
        L = max(0, self.S.shipping_delay)
        self.retailer = Stage(
            "零售商",
            on_hand=self.S.r_onhand,
            backlog=self.S.r_backlog,
            pipeline=[0]*L
        )
        if L > 0 and self.S.r_pipe0 > 0:
            self.retailer.pipeline[0] += self.S.r_pipe0
        elif self.S.r_pipe0 > 0:
            self.retailer.on_hand += self.S.r_pipe0

        self.wholesaler = Stage(
            "經銷商",
            on_hand=self.S.w_onhand,
            backlog=self.S.w_backlog,
            pipeline=[0]*L
        )
        if L > 0 and self.S.w_pipe0 > 0:
            self.wholesaler.pipeline[0] += self.S.w_pipe0
        elif self.S.w_pipe0 > 0:
            self.wholesaler.on_hand += self.S.w_pipe0

        self.distributor = Stage(
            "配銷商",
            on_hand=self.S.d_onhand,
            backlog=self.S.d_backlog,
            pipeline=[0]*L
        )
        if L > 0 and self.S.d_pipe0 > 0:
            self.distributor.pipeline[0] += self.S.d_pipe0
        elif self.S.d_pipe0 > 0:
            self.distributor.on_hand += self.S.d_pipe0

        P = max(0, self.S.production_lead)
        self.factory = Factory(
            on_hand=self.S.f_onhand,
            wip=[0]*P
        )
        if P > 0 and self.S.f_wip0 > 0:
            self.factory.wip[0] += self.S.f_wip0
        elif self.S.f_wip0 > 0:
            self.factory.on_hand += self.S.f_wip0

        # Order queues (downstream -> upstream), info delay = 1 week
        self.orders_rw: List[int] = [0]  # retailer -> wholesaler
        self.orders_wd: List[int] = [0]  # wholesaler -> distributor
        self.orders_df: List[int] = [0]  # distributor -> factory

        # Costs (cumulative)
        self.retail_holding = 0.0
        self.retail_backlog_cost = 0.0
        self.whole_holding = 0.0
        self.whole_backlog_cost = 0.0
        self.dist_holding = 0.0
        self.dist_backlog_cost = 0.0

        # Global metrics
        self.cum_demand = 0
        self.cum_shipped = 0

        # Log + AI + events
        self.log: List[LogRow] = []
        self.f_forecast: Optional[float] = None
        self.active_effects: List[Dict] = []

    @staticmethod
    def _sum(xs: List[int]) -> int:
        return sum(xs) if xs else 0

    def _ensure_cost_fields(self):
        if not hasattr(self, 'retail_holding'): self.retail_holding = 0.0
        if not hasattr(self, 'retail_backlog_cost'): self.retail_backlog_cost = 0.0
        if not hasattr(self, 'whole_holding'): self.whole_holding = 0.0
        if not hasattr(self, 'whole_backlog_cost'): self.whole_backlog_cost = 0.0
        if not hasattr(self, 'dist_holding'): self.dist_holding = 0.0
        if not hasattr(self, 'dist_backlog_cost'): self.dist_backlog_cost = 0.0

    def _poisson(self, lam: float, seed_offset: int) -> int:
        rnd = random.Random(self.S.seed + seed_offset)
        L = math.exp(-lam)
        k, p = 0, 1.0
        while p > L:
            k += 1
            p *= rnd.random()
        return max(0, k-1)

    def _rand(self, key: str, amp: Optional[float] = None) -> float:
        amp = self.S.bot_noise if amp is None else amp
        amp = max(0.0, min(0.9, float(amp)))
        rnd = random.Random(self.S.seed + hash((self.week, key)) % 2_000_000_007)
        return rnd.uniform(1.0 - amp, 1.0 + amp)

    # Demand templates
    def demand_lambda(self, week: int) -> float:
        mode = (self.S.demand_mode or "step").lower()
        p = self.S.demand_params or {}
        if mode == "constant":
            lam = float(p.get("lam", 6))
        elif mode == "step":
            step_week = int(p.get("step_week", 5))
            lam = float(p.get("lam1", 4)) if week < step_week else float(p.get("lam2", 8))
        elif mode == "seasonal":
            base = float(p.get("base", 6))
            amp  = float(p.get("amp", 2))
            period = max(1, int(p.get("period", 6)))
            lam = max(0.1, base + amp * (1 + math.sin(2*math.pi*(week-1)/period))/2.0)
        elif mode == "randwalk":
            base = float(p.get("base", 6))
            drift = float(p.get("drift", 0.0))
            vol = float(p.get("vol", 0.5))
            rnd = random.Random(self.S.seed + week * 17)
            lam = max(0.1, base + drift*week + rnd.gauss(0, vol))
        else:
            lam = 6.0
        return lam

    # Events
    def _activate_events(self):
        for ev in (self.S.events or []):
            if int(ev.get("week", -1)) == self.week:
                duration = int(ev.get("duration", 1))
                self.active_effects.append({
                    "type": ev.get("type"),
                    "value": ev.get("value", 0),
                    "expire": self.week + max(0, duration) - 1,
                    "title": ev.get("title", ""),
                })
        self.active_effects = [e for e in self.active_effects if e["expire"] >= self.week]

    def _effective_params(self) -> Tuple[int, int, float, float, float]:
        ship_delta = 0
        prod_delta = 0
        mult = 1.0
        info_add = 0.0
        for e in self.active_effects:
            t = (e.get("type") or "").lower()
            v = float(e.get("value", 0))
            if t == "shipping_delay_delta":
                ship_delta += int(v)
            elif t == "production_lead_delta":
                prod_delta += int(v)
            elif t == "demand_multiplier":
                mult *= max(0.0, float(v))
            elif t == "info_delay_delta":
                info_add += float(v)
        eff_ship = max(0, self.S.shipping_delay + ship_delta)
        eff_prod = max(0, self.S.production_lead + prod_delta)
        price_mult = 1.0
        return eff_ship, eff_prod, mult, info_add, price_mult

    # AI
    def ai_update(self, last_demand: int):
        if self.f_forecast is None:
            self.f_forecast = float(last_demand)
        else:
            a = float(self.S.ai_alpha)
            self.f_forecast = a * float(last_demand) + (1 - a) * self.f_forecast

    def ai_suggest(self, stage: Stage, effective_lead: float, fallback_rate: Optional[float] = None):
        f = self.f_forecast if self.f_forecast is not None else fallback_rate
        f = max(0.1, f if f is not None else 0.1)
        ip = stage.on_hand + self._sum(stage.pipeline) - stage.backlog
        target = f * (effective_lead + self.S.ai_safety_weeks)
        raw = target - ip
        suggestion = max(0, math.ceil(raw))
        return {"forecast": f, "ip": ip, "target": target, "raw": raw, "suggestion": suggestion}

    # Control
    def reset(self):
        self.__init__(self.S)

    def step(self, player_order: int = None):
        self._ensure_cost_fields()
        if self.week > self.S.weeks:
            return self.state_dict(), {}

        # Activate events & params
        self._activate_events()
        eff_ship, eff_prod, demand_mult, info_add, price_mult = self._effective_params()

        # === 1) Arrivals ===
        arrive_r = self.retailer.pipeline.pop() if self.retailer.pipeline else 0
        arrive_w = self.wholesaler.pipeline.pop() if self.wholesaler.pipeline else 0
        arrive_d = self.distributor.pipeline.pop() if self.distributor.pipeline else 0
        self.retailer.on_hand += arrive_r
        self.wholesaler.on_hand += arrive_w
        self.distributor.on_hand += arrive_d

        # Factory completes WIP
        while len(self.factory.wip) < eff_prod:
            self.factory.wip.insert(0, 0)
        while len(self.factory.wip) > eff_prod:
            self.factory.wip.pop(0)
        factory_complete = self.factory.wip.pop() if self.factory.wip else 0
        factory_available = self.factory.on_hand + factory_complete

        # === 2) Receive orders (info delay = 1w) ===
        lam0 = self.demand_lambda(self.week)
        lam = max(0.1, lam0 * demand_mult)
        cust_demand = self._poisson(lam, seed_offset=self.week)
        self.retailer.backlog += cust_demand

        eff_info = max(1, int(self.S.info_delay + info_add))
        while len(self.orders_rw) < eff_info:
            self.orders_rw.append(0)
        while len(self.orders_wd) < eff_info:
            self.orders_wd.append(0)
        while len(self.orders_df) < eff_info:
            self.orders_df.append(0)
        obs_w = self.orders_rw[eff_info-1] if self.orders_rw else 0
        obs_d = self.orders_wd[eff_info-1] if self.orders_wd else 0
        obs_f = self.orders_df[eff_info-1] if self.orders_df else 0
        self.wholesaler.backlog += obs_w
        self.distributor.backlog += obs_d
        # (Factory demand noted in obs_f; production launch handled later)

        # === 3) Ship upstream->downstream against backlog ===
        def pad(pl, L):
            while len(pl) < L:
                pl.insert(0, 0)

        # Factory -> Distributor
        ship_f2d = min(factory_available, self.distributor.backlog)
        factory_available -= ship_f2d
        self.distributor.backlog -= ship_f2d
        pad(self.distributor.pipeline, eff_ship)
        if eff_ship > 0:
            self.distributor.pipeline[0] += ship_f2d
        else:
            self.distributor.on_hand += ship_f2d

        # Distributor -> Wholesaler
        ship_d2w = min(self.distributor.on_hand, self.wholesaler.backlog)
        self.distributor.on_hand -= ship_d2w
        self.wholesaler.backlog -= ship_d2w
        pad(self.wholesaler.pipeline, eff_ship)
        if eff_ship > 0:
            self.wholesaler.pipeline[0] += ship_d2w
        else:
            self.wholesaler.on_hand += ship_d2w

        # Wholesaler -> Retailer
        ship_w2r = min(self.wholesaler.on_hand, self.retailer.backlog)
        self.wholesaler.on_hand -= ship_w2r
        self.retailer.backlog -= ship_w2r
        pad(self.retailer.pipeline, eff_ship)
        if eff_ship > 0:
            self.retailer.pipeline[0] += ship_w2r
        else:
            self.retailer.on_hand += ship_w2r

        # Retailer -> Customer (immediate)
        ship_to_cust = min(self.retailer.on_hand, self.retailer.backlog)
        self.retailer.on_hand -= ship_to_cust
        self.retailer.backlog -= ship_to_cust

        self.cum_demand += cust_demand
        self.cum_shipped += ship_to_cust

        # === 4) Costs (per-week accumulation) ===
        self.retail_holding += max(0, self.retailer.on_hand) * self.S.holding_cost
        self.retail_backlog_cost += max(0, self.retailer.backlog) * self.S.backlog_cost
        self.whole_holding += max(0, self.wholesaler.on_hand) * self.S.holding_cost
        self.whole_backlog_cost += max(0, self.wholesaler.backlog) * self.S.backlog_cost
        self.dist_holding += max(0, self.distributor.on_hand) * self.S.holding_cost
        self.dist_backlog_cost += max(0, self.distributor.backlog) * self.S.backlog_cost

        # === 5) Place new orders ===
        def base_stock_order(key: str, stage: Stage, observed_down: int, eff_ship_: int) -> int:
            fallback = observed_down if observed_down > 0 else (self.f_forecast or 0.1)
            ai = self.ai_suggest(stage, eff_ship_ + 1.0, fallback_rate=fallback)
            ip = stage.on_hand + self._sum(stage.pipeline) - stage.backlog
            target = ai["forecast"] * (eff_ship_ + self.S.ai_safety_weeks)
            base = max(0, math.ceil(target - ip))
            noisy = int(max(0, round(base * self._rand(key))))
            return noisy

        if self.S.player_role == "retailer":
            order_rw = int(player_order if player_order is not None else 0)
        else:
            order_rw = base_stock_order("retailer", self.retailer, observed_down=cust_demand, eff_ship_=eff_ship)

        if self.S.player_role == "wholesaler":
            order_wd = int(player_order if player_order is not None else 0)
        else:
            order_wd = base_stock_order("wholesaler", self.wholesaler, observed_down=obs_w, eff_ship_=eff_ship)

        if self.S.player_role == "distributor":
            order_df = int(player_order if player_order is not None else 0)
        else:
            order_df = base_stock_order("distributor", self.distributor, observed_down=obs_d, eff_ship_=eff_ship)

        new_orders_rw = [order_rw] + self.orders_rw
        new_orders_wd = [order_wd] + self.orders_wd
        new_orders_df = [order_df] + self.orders_df

        # Launch factory WIP based on last observed upstream order
        while len(self.factory.wip) < eff_prod:
            self.factory.wip.insert(0, 0)
        if len(self.factory.wip) == 0:
            self.factory.on_hand += (self.orders_df[eff_info-1] if self.orders_df else 0)
        else:
            self.factory.wip[0] += (self.orders_df[eff_info-1] if self.orders_df else 0)

        # Commit
        self.orders_rw, self.orders_wd, self.orders_df = new_orders_rw, new_orders_wd, new_orders_df
        self.factory.on_hand = factory_available

        # Log
        self.log.append(LogRow(
            week=self.week, cust_demand=cust_demand, ship_to_cust=ship_to_cust,
            player_order=int(player_order if player_order is not None else 0),
            arrive_r=arrive_r, arrive_w=arrive_w, arrive_d=arrive_d, factory_complete=factory_complete,
            ship_f2d=ship_f2d, ship_d2w=ship_d2w, ship_w2r=ship_w2r,
            retail_on_hand=self.retailer.on_hand, retail_backlog=self.retailer.backlog,
            retail_pipeline=self._sum(self.retailer.pipeline),
            retail_hold_cum=self.retail_holding, retail_backlog_cum=self.retail_backlog_cost,
            wholesale_on_hand=self.wholesaler.on_hand, wholesale_backlog=self.wholesaler.backlog,
            distributor_on_hand=self.distributor.on_hand, distributor_backlog=self.distributor.backlog,
            f_on_hand=self.factory.on_hand, obs_w=obs_w, obs_d=obs_d, obs_f=obs_f,
            order_w=new_orders_wd[0], order_d=new_orders_df[0],
            eff_ship_delay=eff_ship, eff_prod_lead=eff_prod,
            demand_mult=demand_mult, player_role=self.S.player_role
        ))

        # Update AI and week
        self.ai_update(cust_demand)
        self.week += 1
        return self.state_dict(), {}

    @staticmethod
    def _variance(xs: List[float]) -> float:
        n = len(xs)
        if n < 2:
            return 0.0
        m = sum(xs)/n
        return sum((x-m)*(x-m) for x in xs)/(n-1)

    def metrics(self) -> Dict[str, float]:
        fill_rate = (self.cum_shipped / self.cum_demand) if self.cum_demand > 0 else 1.0
        dmd = [r.cust_demand for r in self.log if r.cust_demand is not None]
        var_d = self._variance([float(x) for x in dmd]) if dmd else 0.0
        def bw(series):
            if var_d <= 1e-12:
                return None
            return self._variance([float(x) for x in series]) / var_d
        bw_w = bw([r.order_w for r in self.log if r.order_w is not None]) if self.log else None
        bw_d = bw([r.order_d for r in self.log if r.order_d is not None]) if self.log else None
        bw_f = bw([r.obs_f for r in self.log if r.obs_f is not None]) if self.log else None
        return {"fill_rate": fill_rate, "bullwhip_wholesale": bw_w, "bullwhip_distribution": bw_d, "bullwhip_factory": bw_f}

    def state_dict(self) -> Dict:
        self._ensure_cost_fields()
        return {
            "week": self.week,
            "settings": asdict(self.S),
            "retailer": {
                "on_hand": self.retailer.on_hand, "backlog": self.retailer.backlog,
                "pipeline": list(self.retailer.pipeline),
                "ip": self.retailer.on_hand + self._sum(self.retailer.pipeline) - self.retailer.backlog
            },
            "wholesaler": {
                "on_hand": self.wholesaler.on_hand, "backlog": self.wholesaler.backlog,
                "pipeline": list(self.wholesaler.pipeline)
            },
            "distributor": {
                "on_hand": self.distributor.on_hand, "backlog": self.distributor.backlog,
                "pipeline": list(self.distributor.pipeline)
            },
            "factory": {
                "on_hand": self.factory.on_hand, "wip": list(self.factory.wip)
            },
            "costs": {
                "retail_holding_cum": round(self.retail_holding, 2),
                "retail_backlog_cum": round(self.retail_backlog_cost, 2),
                "wholesale_holding_cum": round(getattr(self, "whole_holding", 0.0), 2),
                "wholesale_backlog_cum": round(getattr(self, "whole_backlog_cost", 0.0), 2),
                "distribution_holding_cum": round(getattr(self, "dist_holding", 0.0), 2),
                "distribution_backlog_cum": round(getattr(self, "dist_backlog_cost", 0.0), 2)
            },
            "log": [asdict(r) for r in self.log],
            "orders": {
                "rw": list(self.orders_rw), "wd": list(self.orders_wd), "df": list(self.orders_df)
            },
            "metrics": self.metrics(),
            "revenue": round(getattr(self, "revenue", 0.0), 2),
            "active_effects": list(self.active_effects)
        }
