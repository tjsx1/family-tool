"""Steuerrechner: Staats- und Gemeindesteuern (Kanton Luzern) und direkte Bundessteuer eines Ehepaars mit Kindern.

Gesetzeswerte stehen in RULES (Quellen: StG LU SRL 620 samt Beschlüssen zur kalten Progression, DBG Art. 36, ESTV-Rundschreiben,
Webseite der Gemeinde). Persönliche Angaben pro Jahr stehen in der Tabelle `tax_inputs`. Gerechnet wird in ganzen Franken wie in der
Veranlagung, ausgegeben in Rappen. Prüfstein ist die Verfügung 2025 in tests/test_app.py: sie muss auf den Rappen stimmen."""
import json
import re
from datetime import date
from fractions import Fraction

from . import budget, household

# Tarif Kanton: (Prozent, Breite der Stufe). Bund: (ab Einkommen, Steuer dort, Franken pro weitere 100).
RULES = {
    2025: {"canton": "1.55", "km": "0.70", "degressive": 80_000, "child_lu": 8_000, "care_lu": 20_100, "care_ch": 25_500, "parent_ch": 263, "pillar": 7_258,
           "lu": [("0", 19_900), ("0.5", 4_100), ("1.5", 1_000), ("2.5", 1_200), ("3", 2_100), ("3.5", 4_200), ("4.5", 66_500), ("5", 38_900), ("5.5", 21_100), ("5.8", 1_265_300)],
           "ch": [(29_700, 0, 1), (53_400, 237, 2), (61_300, 395, 3), (79_100, 929, 4), (94_900, 1_561, 5), (108_600, 2_246, 6), (120_500, 2_960, 7), (130_500, 3_660, 8),
                  (138_300, 4_284, 9), (144_200, 4_815, 10), (148_200, 5_215, 11), (150_300, 5_446, 12), (152_300, 5_686, 13)]},
    2026: {"canton": "1.45", "km": "0.75", "degressive": 80_700, "child_lu": 8_100, "care_lu": 20_200, "care_ch": 25_800, "parent_ch": 263, "pillar": 7_258,
           "lu": [("0", 19_900), ("0.5", 4_100), ("1.5", 1_000), ("2.5", 1_200), ("3", 2_100), ("3.5", 4_200), ("4.5", 66_700), ("5", 38_900), ("5.5", 21_100), ("5.8", 1_266_300)],
           "ch": [(29_700, 0, 1), (53_400, 237, 2), (61_300, 395, 3), (79_100, 929, 4), (94_900, 1_561, 5), (108_700, 2_251, 6), (120_600, 2_965, 7), (130_500, 3_658, 8),
                  (138_400, 4_290, 9), (144_300, 4_821, 10), (148_300, 5_221, 11), (150_400, 5_452, 12), (152_400, 5_692, 13)]},
    2027: {"canton": "1.40", "km": "0.75", "degressive": 81_100, "child_lu": 8_100, "care_lu": 20_300, "care_ch": 25_900, "parent_ch": 264, "pillar": 7_373,
           "lu": [("0", 20_000), ("0.5", 4_100), ("1.5", 1_000), ("2.5", 1_200), ("3", 2_100), ("3.5", 4_300), ("4.5", 66_900), ("5", 39_100), ("5.5", 21_300), ("5.8", 1_272_000)],
           "ch": [(29_900, 0, 1), (53_700, 238, 2), (61_600, 396, 3), (79_500, 933, 4), (95_400, 1_569, 5), (109_200, 2_259, 6), (121_200, 2_979, 7), (131_100, 3_672, 8),
                  (139_100, 4_312, 9), (145_000, 4_843, 10), (149_000, 5_243, 11), (151_100, 5_474, 12), (153_100, 5_714, 13)]},
}
PERSONAL, USV = 50, 24   # Personalsteuer und Sonderabgabe
# Ganze Franken, ausser km und Tage. Alles, was am Pensum hängt, gilt für das erfasste Pensum und wird mitskaliert.
INPUTS = {"kids": 0, "upkeep": 0, "rental": 0, "interest": 0, "pillar_1": 0, "pillar_2": 0, "km_1": 0, "meals_1": 0, "days_2": 0,
          "km_day_2": 0, "childcare": 0, "other_income": 0, "prepaid": 0, "wealth": 0}
# Prämienverbilligung Luzern: Prämienregion 3 (Land), Ehepaar. Jeden Herbst nachführen: was-luzern.ch/berechnung-ipv und SRL 866a.
IPV = {2027: {"limit": 98_867, "adult": 5_352, "child": 1_236, "share": 7}}   # share: Promille eines Prozentpunkts je 100 Franken Einkommen
STATE_ITEM = re.compile(r"staatssteuer|gemeindesteuer", re.I)


def couple() -> tuple[str, str]:
    """Der Rechner gilt für Ehepaare. Person 1: Arbeitsweg als km im Jahr, Person 2: Arbeitstage mal km pro Tag."""
    return (*household.adults(), "–")[:2]


def rules(year: int) -> dict:
    return RULES[max((y for y in RULES if y <= year), default=min(RULES))]


def five(x) -> int:
    """Auf 5 Rappen gerundet, in Rappen."""
    return int(Fraction(x) * 20 + Fraction(1, 2)) * 5


def unit_lu(income: int, r: dict) -> Fraction:
    tax, left = Fraction(0), income
    for pct, width in r["lu"]:
        part = min(left, width)
        tax += Fraction(pct) * part / 100
        left -= part
    return tax


def federal(income: int, r: dict) -> int:
    hit = next((s for s in reversed(r["ch"]) if income >= s[0]), None)
    return hit[1] + (income - hit[0]) // 100 * hit[2] if hit else 0


def assess(year: int, wage: dict, inp: dict, factor: dict | None = None) -> dict:
    """Rechnet wie das Veranlagungsprotokoll. wage = Nettolohn pro Person in Franken, factor = Pensum im Verhältnis zum erfassten."""
    r, factor, (one, two) = rules(year), factor or {}, couple()
    commune = household.commune_rate(year)
    fr = lambda x: int(Fraction(x) + Fraction(1, 2))
    ft, fs = (Fraction(factor.get(p, 1)) for p in (one, two))
    wt, ws = (fr(wage.get(p, 0)) for p in (one, two))
    travel_t, travel_s = fr(inp["km_1"] * ft * Fraction(r["km"])), fr(inp["days_2"] * fs * inp["km_day_2"] * Fraction(r["km"]))
    meals_t, meals_s = fr(inp["meals_1"] * ft), min(3_200, fr(inp["days_2"] * fs * 15))
    other = [min(4_000, max(2_000, fr(Fraction(3 * w, 100)))) if w else 0 for w in (wt, ws)]
    flat = fr(Fraction(inp["rental"], 5))
    upkeep = max(inp["upkeep"], flat)
    pillar = [min(inp[k], r["pillar"]) if w else 0 for k, w in (("pillar_1", wt), ("pillar_2", ws))]
    out = {}
    for side in ("lu", "ch"):
        lu = side == "lu"
        cap = 6_500 if lu else 3_300
        job = [min(cap, travel_t) + meals_t + other[0] if wt else 0, min(cap, travel_s) + meals_s + other[1] if ws else 0]
        insurance = 5_200 + 700 * inp["kids"] if lu else 3_700 + 700 * inp["kids"]
        care = min(inp["childcare"], (r["care_lu"] if lu else r["care_ch"]) * inp["kids"])
        income = wt + ws + inp["other_income"] + inp["rental"] - upkeep
        net = income - sum(job) - inp["interest"] - sum(pillar) - insurance - care
        low = max(0, min(wt - job[0] - pillar[0], ws - job[1] - pillar[1]))
        both = min(low, 5_000) if lu else min(low, max(8_600, min(14_100, fr(Fraction(low, 2)))))
        pure = net - both
        social = [("Degressiver Sozialabzug", max(0, fr(Fraction(14 * (r["degressive"] - pure), 100)))), ("Kinderabzug", r["child_lu"] * inp["kids"]),
                  ("Eigenbetreuung der Kinder", 2_000 * inp["kids"])] if lu else [("Kinderabzug", 6_800 * inp["kids"]), ("Abzug für Verheiratete", 2_800)]
        taxable = max(0, pure - sum(v for _, v in social)) // 100 * 100
        out[side] = {"taxable": taxable, "lines": dict([
            (f"Lohn {one}", wt), (f"Lohn {two}", ws), ("Weitere Einkünfte", inp["other_income"]), ("Eigenmietwert", inp["rental"]), ("Unterhalt Haus", -upkeep),
            (f"Berufskosten {one}", -job[0]), (f"Berufskosten {two}", -job[1]), ("Schuldzinsen", -inp["interest"]), ("Säule 3a", -sum(pillar)),
            ("Versicherungen & Sparzinsen", -insurance), ("Kinderbetreuung durch Dritte", -care), ("Beide erwerbstätig", -both), *((k, -v) for k, v in social)])}
    unit = Fraction(five(unit_lu(out["lu"]["taxable"], r)), 100)
    fire = Fraction(out["lu"]["taxable"], 1000)  # 3 Promille, davon ein Drittel
    parts = [("Staatssteuer", five(unit * Fraction(r["canton"]))), (f"Gemeindesteuer {household.get()['commune']}".strip(), five(unit * Fraction(commune))), ("Personalsteuer", PERSONAL * 100),
             ("Feuerwehrersatzabgabe", five(fire)), ("Sonderabgabe", USV * 100)]
    gross = federal(out["ch"]["taxable"], r)
    bund = max(0, gross - r["parent_ch"] * inp["kids"])
    names = list(dict.fromkeys([*out["lu"]["lines"], *out["ch"]["lines"]]))
    state = sum(v for _, v in parts)
    bund_rp = bund * 100 if bund >= 25 else 0
    return {"year": year, "state_rp": state, "federal_rp": bund_rp, "total_rp": state + bund_rp, "taxable_lu": out["lu"]["taxable"], "taxable_ch": out["ch"]["taxable"],
            "parts": [{"name": n, "amount_rp": v} for n, v in [*parts, ("Direkte Bundessteuer", bund_rp)]],
            "lines": [{"name": n, "lu": out["lu"]["lines"].get(n), "ch": out["ch"]["lines"].get(n)} for n in names
                      if out["lu"]["lines"].get(n) or out["ch"]["lines"].get(n)],
            "units": {"canton": r["canton"], "commune": commune}, "flat_upkeep": upkeep > inp["upkeep"], "rules_year": max((y for y in RULES if y <= year), default=min(RULES))}


# ---------- Daten aus dem Tool ----------

def inputs(con, year: int) -> dict | None:
    """Angaben des Jahres, sonst die des letzten erfassten Jahres. Unterhalt und Vorauszahlung gelten nur für ihr eigenes Jahr."""
    if "steuern" not in household.get(con)["modules"]:
        return None
    row = con.execute("SELECT * FROM tax_inputs WHERE year<=? ORDER BY year DESC LIMIT 1", (year,)).fetchone()
    if not row:
        return None
    data = {**INPUTS, **json.loads(row["data"])}
    return data if row["year"] == year else {**data, "upkeep": 0, "prepaid": 0}


def wages(con, year: int, items: list[dict]) -> tuple[dict, dict, dict]:
    """Nettolohn pro Person in Franken: gebucht, wo schon ein Eingang da ist, sonst geplant. Dazu das Pensum im Verhältnis zum erfassten.

    Der Eingang auf dem Konto ist praktisch der Nettolohn im Lohnausweis."""
    people = couple()
    incomes = [i for i in items if i["kind"] == "income" and i["person"] in people]
    booked: dict = {}
    for t in con.execute("SELECT * FROM transactions WHERE kind='income' AND substr(date,1,4)=?", (str(year),)):
        month = t["date"][:7]
        if f := budget.matching_fixed(t, [i for i in incomes if budget.active(i, month)]):
            booked[(f["id"], month)] = booked.get((f["id"], month), 0) - t["amount_rp"]
    total, done, share = dict.fromkeys(people, 0), dict.fromkeys(people, 0), {p: [] for p in people}
    for n in range(1, 13):
        month = f"{year}-{n:02d}"
        for i in incomes:
            if not budget.is_due(i, month):
                continue
            real = booked.get((i["id"], month))
            total[i["person"]] += real if real is not None else budget.planned(i, month) if i["interval"] == "monthly" else i["amount_rp"]
            done[i["person"]] += real or 0
            if i["pensum"]:
                share[i["person"]].append(Fraction(budget.pensum_at(i, month), i["pensum"]))
    return {p: Fraction(v, 100) for p, v in total.items()}, {p: sum(s) / len(s) if s else Fraction(1) for p, s in share.items()}, done


def upkeep_booked(con, year: int) -> int:
    """Als Hausunterhalt bestätigte Buchungen in Franken. Die Angabe `upkeep` kommt dazu (geplant oder nicht auf dem Konto)."""
    rp = con.execute("SELECT SUM(COALESCE(u.deduct_rp, t.amount_rp)) FROM upkeep u JOIN transactions t ON t.id=u.tx_id WHERE u.counts=1 AND substr(t.date,1,4)=?", (str(year),)).fetchone()[0] or 0
    return max(0, round(rp / 100))


def estimate(con, year: int, items: list[dict] | None = None, changes: dict | None = None) -> dict | None:
    inp = inputs(con, year)
    if inp is None:
        return None
    wage, factor, done = wages(con, year, items if items is not None else budget.recurring(con))
    booked = upkeep_booked(con, year)
    res = assess(year, wage, {**inp, "upkeep": inp["upkeep"] + booked, **(changes or {})}, factor)
    return {**res, "inputs": inp, "upkeep_booked": booked, "booked_rp": sum(done.values()), "own": con.execute("SELECT 1 FROM tax_inputs WHERE year=?", (year,)).fetchone() is not None}


def payments(con, month: str, items: list[dict]) -> list[dict]:
    """Was in diesem Monat ans Steueramt geht. Dezember: Staat und Gemeinde des Jahres samt Ausgleich des Vorjahres. März: Bund des Vorjahres."""
    year, m = int(month[:4]), int(month[5:])
    if m not in (3, 12) or inputs(con, year) is None:
        return []
    prev, before = estimate(con, year - 1, items), inputs(con, year - 1)
    item = next((i for i in items if i["kind"] == "expense" and STATE_ITEM.search(i["name"])), None)
    base = {"category_id": item["category_id"] if item else None, "interval": "yearly", "sub": False}
    if m == 3:
        return [{**base, "name": f"Direkte Bundessteuer {year - 1} (Steuerrechner)", "amount_rp": prev["federal_rp"]}] if prev and prev["federal_rp"] else []
    out = [{**base, "name": f"Staats- und Gemeindesteuern {year} (Steuerrechner)", "amount_rp": estimate(con, year, items)["state_rp"]}]
    if prev and before["prepaid"]:
        # Zu viel Bezahltes schreibt die Gemeinde dem neuen Jahr gut, so wie im November 2026.
        diff = prev["state_rp"] - before["prepaid"] * 100
        out.append({**base, "name": f"{'Nachzahlung' if diff > 0 else 'Guthaben'} Steuern {year - 1} (Steuerrechner)", "amount_rp": diff})
    return out


def with_steps(items: list[dict], sim: list[tuple[int, str, int]]) -> list[dict]:
    """Ausprobierte Pensumsänderungen dazunehmen, ohne sie zu speichern."""
    for rid, month, pensum in sim:
        items = [{**i, "steps": sorted([*(s for s in i["steps"] if s["from_month"] != month), {"from_month": month, "pensum": pensum}], key=lambda s: s["from_month"])}
                 if i["id"] == rid else i for i in items]
    return items


def ipv(res: dict, inp: dict) -> dict:
    """Prämienverbilligung nach § 7 PVG (SRL 866), gerechnet mit den Steuerwerten eines Jahres und den neusten Ansätzen.

    Anders als bei der Steuer zählen Säule 3a, Drittbetreuung und Zweiverdienerabzug nicht, vom Hausunterhalt nur 20% des Eigenmietwerts."""
    r = IPV[max(IPV)]
    lu = {x["name"]: x["lu"] or 0 for x in res["lines"]}
    kids, upkeep = inp["kids"], -lu.get("Unterhalt Haus", 0)
    skip = ("Unterhalt Haus", "Säule 3a", "Kinderbetreuung durch Dritte", "Beide erwerbstätig", "Degressiver Sozialabzug", "Kinderabzug", "Eigenbetreuung der Kinder")
    income = max(0, sum(v for k, v in lu.items() if k not in skip) - min(upkeep, inp["rental"] // 5) + inp["wealth"] // 10 - 9_000 * kids)
    under = income < r["limit"]
    own = Fraction(income, 100) * (10 + Fraction(income * r["share"] // 1000, 100))
    for_kids = Fraction(8, 10) * kids * r["child"] if under else 0
    amount = max(0, 2 * r["adult"] + kids * r["child"] - for_kids - own) + for_kids
    if inp["wealth"] >= 200_000 + 50_000 * kids:
        amount = 0
    return {"income": income, "limit": r["limit"], "amount_rp": five(amount)}


def full_year_ipv(con, year: int, items: list[dict], sim: list[tuple[int, str, int]]) -> dict:
    """Verbilligung, wenn die ausprobierten Pensen das ganze Jahr gelten: ein angebrochenes Jahr sagt wenig."""
    tried = {rid: [{"from_month": f"{year}-01", "pensum": p}] for rid, _, p in sim}
    res = estimate(con, year, [{**i, "steps": tried.get(i["id"], i["steps"])} for i in items])
    return ipv(res, res["inputs"])


def overview(con, today: date, sim: list[tuple[int, str, int]]) -> dict:
    first = con.execute("SELECT MIN(year) FROM tax_inputs").fetchone()[0]
    if first is None:
        return {"years": []}
    items = budget.recurring(con)
    out = []
    for year in range(max(first, today.year), today.year + 2):
        now = estimate(con, year, items)
        if sim:
            new = estimate(con, year, with_steps(items, sim))
            now["sim_total_rp"], now["sim_state_rp"] = new["total_rp"], new["state_rp"]
        # Was bringen 1000 Franken mehr Abzug? Am einfachsten über den Hausunterhalt bzw. die Schuldzinsen gerechnet.
        now["per_1000_rp"] = now["total_rp"] - estimate(con, year, items, {"interest": now["inputs"]["interest"] + 1000})["total_rp"]
        out.append(now)
    return {"years": out, "ipv": {"now": full_year_ipv(con, today.year + 1, items, []), "sim": full_year_ipv(con, today.year + 1, items, sim)}}
