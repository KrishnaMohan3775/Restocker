"""Latent customer demand model (generator-internal; never stored as a feature).

expected units(product, day) =
    base * weekday * yearly_season * trend * events * festival * price_effect
latent demand = Poisson(expected units)

All parameters are drawn once from the seeded parameter stream.
"""

import math
from datetime import date

# Category id -> typical daily units per product at scale 1.0
CATEGORY_BASE = {1: 24, 2: 18, 3: 20, 4: 9, 5: 12, 6: 6, 7: 11, 8: 7, 9: 4, 10: 4}
# Category id -> price elasticity of demand (markdown sensitivity)
CATEGORY_ELASTICITY = {1: 1.2, 2: 1.5, 3: 1.3, 4: 0.7, 5: 1.1, 6: 1.0, 7: 1.3, 8: 0.6, 9: 0.8, 10: 0.8}
# Category id -> (yearly amplitude, day-of-year of the peak)
CATEGORY_SEASON = {1: (0.06, 30), 2: (0.08, 355), 3: (0.10, 300), 4: (0.04, 300), 5: (0.25, 120),
                   6: (0.15, 140), 7: (0.12, 300), 8: (0.05, 300), 9: (0.03, 120), 10: (0.04, 300)}
# Monday..Sunday
WEEKDAY = (0.92, 0.90, 0.94, 0.98, 1.08, 1.25, 1.18)
# (month, day, length in days, multiplier): recurring festive / holiday peaks
FESTIVALS = ((1, 1, 2, 1.25), (8, 15, 2, 1.15), (10, 20, 10, 1.30), (12, 24, 3, 1.25))


def poisson(lam, rng):
    """Deterministic Poisson sample using the given random stream."""
    if lam <= 0:
        return 0
    if lam < 30:
        limit, k, p = math.exp(-lam), 0, 1.0
        while True:
            p *= rng.random()
            if p <= limit:
                return k
            k += 1
    return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))


def festival_multiplier(day):
    for month, start, length, mult in FESTIVALS:
        first = date(day.year, month, start)
        if 0 <= (day - first).days < length:
            return mult
    return 1.0


class DemandModel:
    def __init__(self, products, cfg):
        rng = cfg.rng("demand-parameters")
        events_rng = cfg.rng("demand-events")
        self.params = {}
        for p in products:
            cat = p["category_id"]
            self.params[p["product_id"]] = {
                "base": CATEGORY_BASE[cat] * rng.uniform(0.7, 1.3) * cfg.scale,
                "trend_per_year": rng.uniform(-0.08, 0.15),
                "elasticity": CATEGORY_ELASTICITY[cat] * rng.uniform(0.85, 1.15),
                "season": CATEGORY_SEASON[cat],
                "initial_list_price": float(p["base_price"]),
            }
        # Demand shocks: spikes (1-3 days), quiet periods (3-8 days), rare severe drops (3-7 days)
        self.events = {}
        for p in products:
            mult = [1.0] * cfg.days
            day = 0
            while day < cfg.days:
                r = events_rng.random()
                if r < 0.012:
                    span, factor = events_rng.randint(1, 3), events_rng.uniform(1.5, 2.4)
                elif r < 0.018:
                    span, factor = events_rng.randint(3, 8), events_rng.uniform(0.45, 0.75)
                elif r < 0.021:
                    span, factor = events_rng.randint(3, 7), events_rng.uniform(0.15, 0.35)   # severe drop
                else:
                    day += 1
                    continue
                for k in range(day, min(cfg.days, day + span)):
                    mult[k] = factor
                day += span
            self.events[p["product_id"]] = mult

    def planning_rate(self, product_id):
        """Store's initial planning estimate (long-run base demand)."""
        return self.params[product_id]["base"]

    def expected(self, product_id, day_index, day, sell_price, batch_list_price):
        prm = self.params[product_id]
        amplitude, peak = prm["season"]
        doy = day.timetuple().tm_yday
        season = 1 + amplitude * math.cos(2 * math.pi * (doy - peak) / 365.0)
        trend = 1 + prm["trend_per_year"] * day_index / 365.0
        lam = (prm["base"] * WEEKDAY[day.weekday()] * season * trend
               * self.events[product_id][day_index] * festival_multiplier(day))
        if sell_price is not None and batch_list_price:
            # markdown effect (full elasticity) + list-price level effect (half)
            markdown_ratio = float(sell_price) / float(batch_list_price)
            level_ratio = float(batch_list_price) / prm["initial_list_price"]
            lam *= markdown_ratio ** (-prm["elasticity"]) * level_ratio ** (-0.5 * prm["elasticity"])
        return max(lam, 0.0)
