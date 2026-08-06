"""M3 -- crop water demand by FAO-56 single crop coefficient.

    ETc   = Kc x ET0
    net   = ETc - effective rainfall
    gross = net / application efficiency

Stage transitions are derived per field from that field's own NDVI curve, not
from a regional calendar: a field planted late gets a late development stage.
Double-cropped fields are run as a SEQUENCE of two crops split at the trough
between their NDVI peaks, so the post-wheat crop carries its own Kc curve.

Output is per-field per-decade gross requirement in m3, which is what the
optimizer allocates in M4.
"""
from __future__ import annotations

import json
from datetime import date, datetime

import geopandas as gpd
import numpy as np
import pandas as pd

from common import INTERIM, RAW, load_config, log, season_decades

CFG = load_config("aoi")
CROPS = load_config("crop_coefficients")
IRR = load_config("irrigation")
SD = IRR["stage_detection"]
CRS = CFG["projection"]["working_crs"]

MM_HA_TO_M3 = 10.0   # 1 mm depth over 1 ha = 10 m3


def decade_frame() -> pd.DataFrame:
    """ET0 and effective rainfall per decade, from the daily ERA5 series."""
    raw = json.loads((RAW / "weather" / "openmeteo_daily.json").read_text())["daily"]
    df = pd.DataFrame({
        "date": [datetime.strptime(t, "%Y-%m-%d").date() for t in raw["time"]],
        "et0": raw["et0_fao_evapotranspiration"],
        "rain": raw["precipitation_sum"],
    }).fillna(0.0)

    s = CFG["season"]
    y0, m0, d0 = map(int, str(s["start"]).split("-"))
    y1, m1, d1 = map(int, str(s["end"]).split("-"))
    decs = season_decades(date(y0, m0, d0), date(y1, m1, d1))

    rows = []
    for label, first, last in decs:
        m = df[(df.date >= first) & (df.date <= last)]
        rows.append({"decade": label, "month": first.month,
                     "et0_mm": m.et0.sum(), "rain_mm": m.rain.sum(),
                     "days": len(m)})
    dec = pd.DataFrame(rows)

    # USDA SCS effective rainfall, computed monthly then split back across the
    # month's decades in proportion to their measured rainfall.
    er = IRR["effective_rainfall"]
    eff = []
    for month, grp in dec.groupby("month"):
        p = grp.rain_mm.sum()
        if p <= 0:
            eff += [0.0] * len(grp)
            continue
        p_eff = (p * (125 - 0.2 * p) / 125 if p <= er["threshold_mm"]
                 else 125 + 0.1 * p)
        p_eff = max(p_eff, 0.0)
        eff += list(grp.rain_mm / p * p_eff)
    dec["rain_eff_mm"] = eff
    return dec


def find_cycles(norm: np.ndarray, months: np.ndarray, double: bool) -> list:
    """Return [(start_idx, end_idx)] covering each crop cycle in the season."""
    n = len(norm)
    if not double:
        return [(0, n - 1)]
    dc = load_config("processing")["crop_typing"]["double_crop"]
    first = np.where(np.isin(months, dc["first_peak_months"]))[0]
    second = np.where(np.isin(months, dc["second_peak_months"]))[0]
    if len(first) == 0 or len(second) == 0:
        return [(0, n - 1)]
    p1 = first[int(np.argmax(norm[first]))]
    p2 = second[int(np.argmax(norm[second]))]
    if p2 <= p1:
        return [(0, n - 1)]
    trough = p1 + int(np.argmin(norm[p1:p2 + 1]))
    if trough - 0 < SD["min_cycle_decades"] or n - 1 - trough < SD["min_cycle_decades"]:
        return [(0, n - 1)]
    return [(0, trough), (trough + 1, n - 1)]


def stage_kc(norm: np.ndarray, lo: int, hi: int, crop: dict) -> np.ndarray:
    """Kc per decade across one crop cycle, from NDVI-derived stage dates.

    FAO-56 Figure 25 construction: Kc_ini over the initial stage, a linear ramp
    to Kc_mid over development, Kc_mid over mid-season, then a linear ramp to
    Kc_end over the late stage.
    """
    seg = norm[lo:hi + 1]
    m = len(seg)
    kc = np.zeros(m)
    if m == 0:
        return kc

    peak = int(np.argmax(seg))

    # Stage boundaries are anchored to the peak and found by walking outward,
    # not by taking the first threshold crossing in the season. On a bare
    # pre-planting baseline the NDVI is flat and noisy, so a single speckly
    # decade trips a first-crossing test and back-dates planting by months:
    # measured here, first-crossing put 225 of 360 cotton parcels "in the
    # ground" in March. Walking back from the peak takes the last sustained
    # rise instead, which is the real emergence.
    def last_below_before_peak(thresh: float, default: int) -> int:
        idx = np.where(seg[:peak + 1] < thresh)[0]
        return int(idx[-1]) + 1 if len(idx) else default

    emerge = last_below_before_peak(SD["emergence_fraction"], 0)
    full = last_below_before_peak(SD["full_canopy_fraction"], peak)
    # Late season begins at the first sustained fall away from full canopy.
    below_after = np.where(seg[peak:] < SD["senescence_fraction"])[0]
    senesce = peak + int(below_after[0]) - 1 if len(below_after) else m - 1

    emerge = min(emerge, peak)
    full = min(max(full, emerge), peak)
    senesce = max(senesce, full)

    ref = crop["stage_days_reference"]
    dpd = CFG["season"]["decade_days"]
    perennial = bool(crop.get("perennial", False))

    if perennial:
        # No planting or harvest inside the season; the canopy persists.
        plant, harvest = 0, m - 1
    else:
        # Planting precedes emergence by the published initial-stage length.
        # This is what puts cotton's planting in late April without any
        # calendar being hardcoded -- emergence comes from the field's NDVI.
        plant = max(0, emerge - int(round(ref["ini"] / dpd)))
        # Harvest is bounded by the published late-stage length rather than by
        # an NDVI threshold. After harvest the signal here does NOT return to
        # bare soil: next season's winter wheat is sown in October, so NDVI
        # rises again. Thresholding on it would leave Kc switched on all
        # autumn. Onset of senescence is still taken from NDVI.
        harvest = min(senesce + int(round(ref["late"] / dpd)), m - 1)
    harvest = max(harvest, senesce)

    k_ini, k_mid, k_end = crop["kc_ini"], crop["kc_mid"], crop["kc_end"]
    for i in range(m):
        if i < plant or i > harvest:
            kc[i] = 0.0        # no crop in the ground; no irrigation demand
        elif i < emerge:
            kc[i] = k_ini
        elif i < full:
            f = (i - emerge) / max(full - emerge, 1)
            kc[i] = k_ini + f * (k_mid - k_ini)
        elif i <= senesce:
            kc[i] = k_mid
        else:
            f = (i - senesce) / max(harvest - senesce, 1)
            kc[i] = k_mid + f * (k_end - k_mid)
    return kc


def build_kc(parcels: pd.DataFrame, ndvi: np.ndarray,
             months: np.ndarray) -> tuple[np.ndarray, list]:
    """Kc matrix (parcels x decades) plus the crop sequence used per parcel."""
    kc = np.zeros_like(ndvi)
    seqs = []
    for i, cluster in enumerate(parcels.crop_type_inferred.values):
        base = cluster.rsplit("_", 1)[0] if cluster[-1].isdigit() else cluster
        sequence = CROPS["cluster_crop_map"].get(
            base, CROPS["cluster_crop_map"]["other_summer_crop"])
        v = ndvi[i]
        rng = v.max() - v.min()
        norm = (v - v.min()) / (rng if rng > 1e-6 else 1.0)
        cycles = find_cycles(norm, months, double=len(sequence) > 1)
        # If a double-crop parcel did not resolve into two cycles, fall back to
        # the first crop only rather than silently applying the wrong Kc.
        used = sequence if len(cycles) == len(sequence) else sequence[:len(cycles)]
        for (lo, hi), crop_key in zip(cycles, used):
            kc[i, lo:hi + 1] = stage_kc(norm, lo, hi, CROPS["crops"][crop_key])
        seqs.append("+".join(used))
    return kc, seqs


def main() -> None:
    log("=" * 68)
    log("Ariq M3 -- crop water demand (FAO-56)")
    log("=" * 68)

    parcels = gpd.read_parquet(INTERIM / "parcels_ndvi.parquet")
    ndvi_cols = [c for c in parcels.columns if c.startswith("ndvi_")]
    ndvi = parcels[ndvi_cols].values
    labels = [c.replace("ndvi_", "") for c in ndvi_cols]

    dec = decade_frame()
    assert list(dec.decade) == labels, "decade grids disagree"
    et0 = dec.et0_mm.values
    rain_eff = dec.rain_eff_mm.values
    months = dec.month.values

    log(f"\n{len(parcels)} parcels x {len(labels)} decades")
    log(f"season ET0 {et0.sum():.0f} mm, rainfall {dec.rain_mm.sum():.0f} mm, "
        f"effective {rain_eff.sum():.0f} mm", 1)

    log("\nderiving stage transitions from each field's own NDVI curve")
    kc, seqs = build_kc(parcels, ndvi, months)
    parcels["crop_sequence"] = seqs
    n_double = sum("+" in s for s in seqs)
    log(f"  {n_double} parcels resolved as double-cropped sequences", 1)

    # FAO-56 water balance, per decade.
    etc = kc * et0[None, :]                                   # mm
    net = np.maximum(etc - rain_eff[None, :], 0.0)            # mm
    ae = IRR["application_efficiency"]["value"]
    gross_mm = net / ae                                       # mm
    area_ha = parcels.area_ha.values[:, None]
    gross_m3 = gross_mm * area_ha * MM_HA_TO_M3               # m3

    parcels["etc_mm"] = etc.sum(axis=1)
    parcels["net_mm"] = net.sum(axis=1)
    parcels["gross_mm"] = gross_mm.sum(axis=1)
    parcels["gross_m3"] = gross_m3.sum(axis=1)
    parcels["gross_m3_per_ha"] = parcels.gross_m3 / parcels.area_ha

    for j, lab in enumerate(labels):
        parcels[f"demand_m3_{lab}"] = gross_m3[:, j]

    log(f"\napplication efficiency {ae:.2f} "
        f"({IRR['application_efficiency']['method']})")

    log("\nBY INFERRED CROP")
    log("-" * 76)
    log(f"{'crop':<32} {'n':>5} {'ha':>8} {'ETc mm':>8} {'net mm':>8} "
        f"{'m3/ha':>9}")
    for crop, sub in parcels.groupby("crop_type_inferred"):
        log(f"{crop:<32} {len(sub):5d} {sub.area_ha.sum():8.0f} "
            f"{sub.etc_mm.mean():8.0f} {sub.net_mm.mean():8.0f} "
            f"{sub.gross_m3_per_ha.mean():9.0f}")

    tot_ha = parcels.area_ha.sum()
    tot_m3 = parcels.gross_m3.sum()
    per_ha = tot_m3 / tot_ha
    log("\nDISTRICT TOTAL")
    log("-" * 76)
    log(f"  irrigated area          {tot_ha:12,.0f} ha")
    log(f"  gross field requirement {tot_m3:12,.0f} m3")
    log(f"  per hectare             {per_ha:12,.0f} m3/ha")

    # Sanity check against a published norm. ICWC reports specific water
    # consumption in the Syr Darya basin at 10.4 thousand m3/ha. That figure is
    # basin-level and includes conveyance loss, so a field-gross number below
    # it is expected; this pipeline adds conveyance in M4.
    norm = 10400.0
    ratio = per_ha / norm
    log(f"\n  published basin norm    {norm:12,.0f} m3/ha  (ICWC, Syr Darya)")
    log(f"  ratio to norm           {ratio:12.2f}x")
    if 0.5 <= ratio <= 2.0:
        log("  within the 2x sanity band -- proceeding")
    else:
        log("  *** OUTSIDE the 2x band -- debug before continuing ***")

    out = INTERIM / "demand.parquet"
    parcels.to_parquet(out)
    dec.to_csv(INTERIM / "decades.csv", index=False)
    log(f"\nwrote {out}")
    log(f"wrote {INTERIM / 'decades.csv'}")

    peak = np.argsort(gross_m3.sum(axis=0))[-3:][::-1]
    log("\npeak demand decades: " + ", ".join(
        f"{labels[j]} ({gross_m3[:, j].sum() / 1e6:.1f} Mm3)" for j in peak))


if __name__ == "__main__":
    main()
