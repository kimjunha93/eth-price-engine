"""트레이딩뷰 대표 지표 22개 가족 × 모드(진입/청산 규칙 쌍) 정의.

각 모드 = (진입 조건 E, 청산 조건 X, 지표 가족, 파라미터).
- 'core' 모드: 가족당 2개씩 뽑은 기본 세팅. 지표 개수 1~4개 조합의 전수 탐색(Tier A)에 사용.
- 나머지: 확장 모드(Tier B: 1~2개 전수 탐색, Tier C: 트레일링 스탑 조합)에 사용.
모든 조건은 t일 종가까지의 정보만 사용(룩어헤드 0). NaN 비교는 False.
"""
from __future__ import annotations

import numpy as np

import common as C


def _m(fam, mid, desc, E, X, core, params):
    E = np.asarray(E, bool) & True
    X = np.asarray(X, bool) & True
    return dict(id=f"{fam}.{mid}", family=fam, desc=desc, E=E, X=X, core=core, params=dict(params))


# ------------------------------------------------------------------- 1. SMA
def fam_sma(D, p=None):
    p = {"short": 20, "mid": 50, "long": 200, **(p or {})}
    c = D.c
    s, m, l = C.sma(c, p["short"]), C.sma(c, p["mid"]), C.sma(c, p["long"])
    rise_s = np.concatenate([[False], s[1:] > s[:-1]])
    out = [
        _m("SMA", "close>short", f"종가>SMA{p['short']}", c > s, c < s, True, p),
        _m("SMA", "close>mid", f"종가>SMA{p['mid']}", c > m, c < m, True, p),
        _m("SMA", "close>long", f"종가>SMA{p['long']}", c > l, c < l, False, p),
        _m("SMA", "short>mid", f"SMA{p['short']}>SMA{p['mid']}", s > m, s < m, False, p),
        _m("SMA", "mid>long", f"SMA{p['mid']}>SMA{p['long']}", m > l, m < l, False, p),
        _m("SMA", "short_rise", f"SMA{p['short']} 상승", rise_s, ~rise_s & ~np.isnan(s), False, p),
        _m("SMA", "close>short&rise", f"종가>SMA{p['short']} & 상승", (c > s) & rise_s, c < s, False, p),
        _m("SMA", "stack", f"종가>SMA{p['short']}>SMA{p['mid']}", (c > s) & (s > m), c < s, False, p),
    ]
    return out


# ------------------------------------------------------------------- 2. EMA
def fam_ema(D, p=None):
    p = {"fast": 12, "slow": 26, "mid": 21, "mid_long": 50, "long": 200, **(p or {})}
    c = D.c
    ef, es = C.ema(c, p["fast"]), C.ema(c, p["slow"])
    em, eml, el = C.ema(c, p["mid"]), C.ema(c, p["mid_long"]), C.ema(c, p["long"])
    rise = np.concatenate([[False], em[1:] > em[:-1]])
    out = [
        _m("EMA", "close>mid", f"종가>EMA{p['mid']}", c > em, c < em, True, p),
        _m("EMA", "fast>slow", f"EMA{p['fast']}>EMA{p['slow']}", ef > es, ef < es, True, p),
        _m("EMA", "mid>mid_long", f"EMA{p['mid']}>EMA{p['mid_long']}", em > eml, em < eml, False, p),
        _m("EMA", "close>mid_long", f"종가>EMA{p['mid_long']}", c > eml, c < eml, False, p),
        _m("EMA", "close>long", f"종가>EMA{p['long']}", c > el, c < el, False, p),
        _m("EMA", "fast>slow&close>slow", f"EMA{p['fast']}>EMA{p['slow']} & 종가>EMA{p['slow']}",
           (ef > es) & (c > es), ef < es, False, p),
        _m("EMA", "close>mid&rise", f"종가>EMA{p['mid']} & 상승", (c > em) & rise, c < em, False, p),
        _m("EMA", "cross_fast_slow", f"EMA{p['fast']}↑EMA{p['slow']} 돌파", C.cross_up(ef, es), C.cross_down(ef, es), False, p),
    ]
    return out


# ------------------------------------------------------------------- 3. KAMA
def fam_kama(D, p=None):
    p = {"n": 10, "fast": 2, "slow": 30, **(p or {})}
    c = D.c
    k = C.kama(c, p["n"], p["fast"], p["slow"])
    rise = np.concatenate([[False], k[1:] > k[:-1]])
    out = [
        _m("KAMA", "close>kama", f"종가>KAMA{p['n']}", c > k, c < k, True, p),
        _m("KAMA", "rise", f"KAMA{p['n']} 상승", rise, ~rise & ~np.isnan(k), True, p),
        _m("KAMA", "close>kama&rise", f"종가>KAMA{p['n']} & 상승", (c > k) & rise, c < k, False, p),
    ]
    return out


# ------------------------------------------------------------------- 4. Supertrend
def fam_supertrend(D, p=None):
    p = {"period": 10, "mult": 3.0, "period2": 7, "mult2": 2.0, **(p or {})}
    out = []
    for tag, per, mul, core in [("st1", p["period"], p["mult"], True), ("st2", p["period2"], p["mult2"], True)]:
        st, d = C.supertrend(D.h, D.l, D.c, per, mul)
        up = d == 1
        flip_up = np.concatenate([[False], up[1:] & ~up[:-1]])
        flip_dn = np.concatenate([[False], ~up[1:] & up[:-1]])
        pp = dict(p)
        out.append(_m("Supertrend", f"{tag}_state", f"Supertrend({per},{mul}) 상승", up, d == -1, core, pp))
        out.append(_m("Supertrend", f"{tag}_flip", f"Supertrend({per},{mul}) 상승 전환", flip_up, flip_dn, False, pp))
    # 추가 (14,3), (20,3) 모드
    for per, mul in [(14, 3.0), (20, 2.0)]:
        st, d = C.supertrend(D.h, D.l, D.c, per, mul)
        up = d == 1
        out.append(_m("Supertrend", f"st{per}_state", f"Supertrend({per},{mul}) 상승", up, d == -1, False, p))
    return out


# ------------------------------------------------------------------- 5. Ichimoku
def fam_ichimoku(D, p=None):
    p = {"tenkan": 9, "kijun": 26, "senkou": 52, "disp": 26, **(p or {})}
    c = D.c
    tk, kj, sa, sb, chik = C.ichimoku(D.h, D.l, c, p["tenkan"], p["kijun"], p["senkou"], p["disp"])
    top = np.fmax(sa, sb)
    bot = np.fmin(sa, sb)
    out = [
        _m("Ichimoku", "above_cloud", f"종가>구름대 상단({p['kijun']}/{p['senkou']})", c > top, c < top, True, p),
        _m("Ichimoku", "tk", f"전환선>기준선 & 종가>기준선", (tk > kj) & (c > kj), tk < kj, True, p),
        _m("Ichimoku", "above_cloud_exit_bottom", "종가>구름 상단 / 구름 하단 이탈", c > top, c < bot, False, p),
        _m("Ichimoku", "above_kijun", f"종가>기준선({p['kijun']})", c > kj, c < kj, False, p),
        _m("Ichimoku", "chikou", f"후행스팬(종가>{p['disp']}일전 종가)", c > chik, c < chik, False, p),
        _m("Ichimoku", "full", "구름 위 & 전환>기준 & 후행스팬", (c > top) & (tk > kj) & (c > chik),
           (c < bot) | (tk < kj) | (c < chik), False, p),
        _m("Ichimoku", "tk_cross", "전환선↑기준선 돌파 / ↓", C.cross_up(tk, kj), C.cross_down(tk, kj), False, p),
    ]
    return out


# ------------------------------------------------------------------- 6. Donchian
def fam_donchian(D, p=None):
    p = {"n1": 20, "n2": 55, "n3": 100, "n_x": 10, **(p or {})}
    h, l, c = D.h, D.l, D.c
    out = []
    for tag, n, core in [("d1", p["n1"], True), ("d2", p["n2"], True), ("d3", p["n3"], False)]:
        up, lo = C.donchian(h, l, n)
        up, lo = C.shift(up, 1), C.shift(lo, 1)
        out.append(_m("Donchian", f"{tag}_break", f"{n}일 신고가 돌파 / 저가 이탈", c > up, c < lo, core,
                      {"n": n, **p}))
        if tag == "d1":
            mid = (up + lo) / 2
            out.append(_m("Donchian", "d1_mid", f"{n}일 신고가 돌파 / 채널 중단 이탈", c > up, c < mid, False, {"n": n, **p}))
            lo10 = C.shift(C.rolling_min(l, p["n_x"]), 1)
            out.append(_m("Donchian", "d1_low10", f"{n}일 신고가 돌파 / {p['n_x']}일 저가 이탈", c > up, c < lo10, False,
                          {"n": n, **p}))
            out.append(_m("Donchian", "d1_midstate", f"{n}일 채널 중단 위/아래", c > mid, c < mid, False, {"n": n, **p}))
    return out


# ------------------------------------------------------------------- 7. Keltner
def fam_keltner(D, p=None):
    p = {"n": 20, "atr_n": 10, "mult": 2.0, **(p or {})}
    c = D.c
    mid, up, lo = C.keltner(c, D.h, D.l, p["n"], p["atr_n"], p["mult"])
    out = [
        _m("Keltner", "break_mid", f"종가>상단(EMA{p['n']}+{p['mult']}ATR{p['atr_n']}) / EMA 이탈", c > up, c < mid, True, p),
        _m("Keltner", "break_bands", "종가>상단 / 종가<하단", c > up, c < lo, True, p),
        _m("Keltner", "break_lower10", f"1.5ATR 상단 돌파 / 하단 이탈", c > (mid + 1.5 * (up - mid)), c < lo, False, p),
    ]
    return out


# ------------------------------------------------------------------- 8. Heikin Ashi
def fam_heikin(D, p=None):
    p = {"bull": 2, "bear": 1, **(p or {})}
    ho, hc = C.heikin_ashi(D.o, D.h, D.l, D.c)
    bull = hc > ho
    bear = hc < ho
    def consec(x, k):
        out = np.ones(len(x), bool)
        for s in range(k):
            out &= np.concatenate([np.zeros(s, bool), x[:len(x) - s]]) if s > 0 else x
        return out
    out = [
        _m("HeikinAshi", "ha1", "HA 양봉 / 음봉", bull, bear, True, p),
        _m("HeikinAshi", "ha2", f"HA {p['bull']}연속 양봉 / 음봉", consec(bull, p["bull"]), bear, True, p),
        _m("HeikinAshi", "ha3", "HA 3연속 양봉 / 음봉", consec(bull, 3), bear, False, p),
        _m("HeikinAshi", "ha2_2", "HA 2연속 양봉 / 2연속 음봉", consec(bull, 2), consec(bear, 2), False, p),
        _m("HeikinAshi", "ha_close_high", "HA 양봉 & HA 종가 상승", bull & np.concatenate([[False], hc[1:] > hc[:-1]]), bear, False, p),
    ]
    return out


# ------------------------------------------------------------------- 9. Parabolic SAR
def fam_psar(D, p=None):
    p = {"step": 0.02, "max": 0.2, **(p or {})}
    sar, tr = C.psar(D.h, D.l, D.c, p["step"], p["max"])
    up = tr == 1
    flip_up = np.concatenate([[False], up[1:] & ~up[:-1]])
    flip_dn = np.concatenate([[False], ~up[1:] & up[:-1]])
    out = [
        _m("PSAR", "state", f"SAR 상승 추세(step {p['step']})", up, tr == -1, True, p),
        _m("PSAR", "flip", "SAR 상승 전환 / 하락 전환", flip_up, flip_dn, True, p),
    ]
    sar2, tr2 = C.psar(D.h, D.l, D.c, 0.01, 0.1)
    out.append(_m("PSAR", "state_slow", "SAR(0.01,0.1) 상승 추세", tr2 == 1, tr2 == -1, False, p))
    return out


# ------------------------------------------------------------------- 10. RSI
def fam_rsi(D, p=None):
    p = {"n": 14, "lo": 30, "hi": 70, "n2": 7, **(p or {})}
    c = D.c
    r = C.rsi(c, p["n"])
    r7 = C.rsi(c, p["n2"])
    out = [
        _m("RSI", "rsi50", f"RSI({p['n']})>50", r > 50, r < 50, True, p),
        _m("RSI", "oversold_recovery", f"RSI({p['n']}) {p['lo']} 상향 돌파 / {p['hi']} 도달 시 청산",
           C.cross_up(r, p["lo"]), r > p["hi"], True, p),
        _m("RSI", "rsi60_exit50", f"RSI({p['n']})>60 / <50", r > 60, r < 50, False, p),
        _m("RSI", "cross50", f"RSI({p['n']}) 50 상향/하향 돌파", C.cross_up(r, 50), C.cross_down(r, 50), False, p),
        _m("RSI", "state_lo", f"RSI({p['n']})>{p['lo']}", r > p["lo"], r < p["lo"], False, p),
        _m("RSI", "rsi7_50", f"RSI({p['n2']})>50", r7 > 50, r7 < 50, False, p),
        _m("RSI", "os_exit50", f"RSI({p['n']}) {p['lo']} 돌파 / 50 하향 돌파", C.cross_up(r, p["lo"]), C.cross_down(r, 50), False, p),
    ]
    return out


# ------------------------------------------------------------------- 11. Stochastic
def fam_stoch(D, p=None):
    p = {"k": 14, "smooth": 3, "d": 3, "lo": 30, "hi": 70, **(p or {})}
    k, d = C.stoch(D.h, D.l, D.c, p["k"], p["smooth"], p["d"])
    cross_u = C.cross_up(k, d)
    cross_d = C.cross_down(k, d)
    out = [
        _m("Stochastic", "kd", f"Stoch %K>{p['d']} %D", k > d, k < d, True, p),
        _m("Stochastic", "os_cross", f"%K↑%D (K<{p['lo']}) / %K↓%D (K>{p['hi']})",
           cross_u & (k < p["lo"]), cross_d & (k > p["hi"]), True, p),
        _m("Stochastic", "k50", "%K>50", k > 50, k < 50, False, p),
        _m("Stochastic", "k80_20", "%K>80 / %K<20", k > 80, k < 20, False, p),
        _m("Stochastic", "cross", "%K %D 상향/하향 돌파", cross_u, cross_d, False, p),
    ]
    return out


# ------------------------------------------------------------------- 12. CCI
def fam_cci(D, p=None):
    p = {"n": 20, "th": 100, **(p or {})}
    cci = C.cci(D.h, D.l, D.c, p["n"])
    out = [
        _m("CCI", "zero", f"CCI({p['n']})>0", cci > 0, cci < 0, True, p),
        _m("CCI", "above100_exit0", f"CCI>{p['th']} / CCI<0", cci > p["th"], cci < 0, True, p),
        _m("CCI", "cross_neg100", f"CCI -100 상향 돌파 / {p['th']} 도달 청산", C.cross_up(cci, -100), cci > p["th"], False, p),
        _m("CCI", "above100_neg100", f"CCI>{p['th']} / CCI<-100", cci > p["th"], cci < -100, False, p),
        _m("CCI", "above200", "CCI>200 / CCI<0", cci > 200, cci < 0, False, p),
    ]
    return out


# ------------------------------------------------------------------- 13. Williams %R
def fam_williams(D, p=None):
    p = {"n": 14, "lo": -80, "hi": -20, **(p or {})}
    w = C.williams_r(D.h, D.l, D.c, p["n"])
    out = [
        _m("WilliamsR", "wr50", f"%R>{-50}", w > -50, w < -50, True, p),
        _m("WilliamsR", "os_cross", f"%R {p['lo']} 상향 돌파 / {p['hi']} 도달 청산", C.cross_up(w, p["lo"]), w > p["hi"], True, p),
        _m("WilliamsR", "wr20_80", f"%R>{p['hi']} / %R<{p['lo']}", w > p["hi"], w < p["lo"], False, p),
        _m("WilliamsR", "cross50", "%R -50 상향/하향 돌파", C.cross_up(w, -50), C.cross_down(w, -50), False, p),
    ]
    return out


# ------------------------------------------------------------------- 14. ROC
def fam_roc(D, p=None):
    p = {"n": 10, "n2": 21, "th": 5.0, **(p or {})}
    c = D.c
    r10, r21 = C.roc(c, p["n"]), C.roc(c, p["n2"])
    out = [
        _m("ROC", "zero", f"ROC({p['n']})>0", r10 > 0, r10 < 0, True, p),
        _m("ROC", "above_th", f"ROC({p['n']})>{p['th']}% / <0", r10 > p["th"], r10 < 0, True, p),
        _m("ROC", "roc21", f"ROC({p['n2']})>0", r21 > 0, r21 < 0, False, p),
        _m("ROC", "above10_exit_neg5", f"ROC({p['n']})>10% / <-5%", r10 > 10, r10 < -5, False, p),
        _m("ROC", "roc21_above10", f"ROC({p['n2']})>10% / <0", r21 > 10, r21 < 0, False, p),
    ]
    return out


# ------------------------------------------------------------------- 15. MACD
def fam_macd(D, p=None):
    p = {"fast": 12, "slow": 26, "sig": 9, **(p or {})}
    m, s, hst = C.macd(D.c, p["fast"], p["slow"], p["sig"])
    hst_rise = np.concatenate([[False], hst[1:] > hst[:-1]])
    out = [
        _m("MACD", "macd>signal", f"MACD({p['fast']},{p['slow']},{p['sig']})>시그널", m > s, m < s, True, p),
        _m("MACD", "macd>0", "MACD>0", m > 0, m < 0, True, p),
        _m("MACD", "cross_signal", "MACD↑시그널 / ↓시그널", C.cross_up(m, s), C.cross_down(m, s), False, p),
        _m("MACD", "macd>signal&>0", "MACD>시그널 & MACD>0", (m > s) & (m > 0), m < s, False, p),
        _m("MACD", "hist_rise", "히스토그램>0 & 상승 / <0", (hst > 0) & hst_rise, hst < 0, False, p),
        _m("MACD", "cross_zero", "MACD 0 상향/하향 돌파", C.cross_up(m, 0), C.cross_down(m, 0), False, p),
    ]
    return out


# ------------------------------------------------------------------- 16. ADX
def fam_adx(D, p=None):
    p = {"n": 14, "th": 25, **(p or {})}
    ax, pdi, mdi = C.adx(D.h, D.l, D.c, p["n"])
    out = [
        _m("ADX", "adx>th&di+", f"ADX>{p['th']} & +DI>-DI / +DI<-DI", (ax > p["th"]) & (pdi > mdi), pdi < mdi, True, p),
        _m("ADX", "di", "+DI>-DI / +DI<-DI", pdi > mdi, pdi < mdi, True, p),
        _m("ADX", "adx20", "ADX>20 & +DI>-DI / (ADX<20 또는 +DI<-DI)",
           (ax > 20) & (pdi > mdi), (ax < 20) | (pdi < mdi), False, p),
        _m("ADX", "di_cross", "+DI↑-DI / ↓", C.cross_up(pdi, mdi), C.cross_down(pdi, mdi), False, p),
    ]
    return out


# ------------------------------------------------------------------- 17. OBV
def fam_obv(D, p=None):
    p = {"sma": 20, "brk": 20, "slope": 5, **(p or {})}
    obv = C.obv(D.c, D.v)
    osma = C.sma(obv, p["sma"])
    hi = C.shift(C.rolling_max(obv, p["brk"]), 1)
    lo = C.shift(C.rolling_min(obv, p["brk"]), 1)
    out = [
        _m("OBV", "above_sma", f"OBV>OBV SMA{p['sma']}", obv > osma, obv < osma, True, p),
        _m("OBV", "break_high", f"OBV {p['brk']}일 신고가 / OBV SMA{sma_dummy(p)} 이탈", obv > hi, obv < osma, True, p),
        _m("OBV", "slope", f"OBV>{p['slope']}일 전", obv > C.shift(obv, p["slope"]), obv < C.shift(obv, p["slope"]), False, p),
        _m("OBV", "break_low", f"OBV {p['brk']}일 신고가 / 신저가", obv > hi, obv < lo, False, p),
        _m("OBV", "above_sma30", "OBV>OBV SMA30", obv > C.sma(obv, 30), obv < C.sma(obv, 30), False, p),
    ]
    return out


def sma_dummy(p):
    return p["sma"]


# ------------------------------------------------------------------- 18. MFI
def fam_mfi(D, p=None):
    p = {"n": 14, "lo": 20, "hi": 80, **(p or {})}
    m = C.mfi(D.h, D.l, D.c, D.v, p["n"])
    out = [
        _m("MFI", "mfi50", f"MFI({p['n']})>50", m > 50, m < 50, True, p),
        _m("MFI", "os_recovery", f"MFI {p['lo']} 상향 돌파 / {p['hi']} 도달 청산", C.cross_up(m, p["lo"]), m > p["hi"], True, p),
        _m("MFI", "mfi80_20", f"MFI>{p['hi']} / <{p['lo']}", m > p["hi"], m < p["lo"], False, p),
        _m("MFI", "state_lo", f"MFI>{p['lo']} / <{p['lo']}", m > p["lo"], m < p["lo"], False, p),
    ]
    return out


# ------------------------------------------------------------------- 19. CMF
def fam_cmf(D, p=None):
    p = {"n": 20, "th": 0.05, **(p or {})}
    m = C.cmf(D.h, D.l, D.c, D.v, p["n"])
    out = [
        _m("CMF", "cmf>0", f"CMF({p['n']})>0", m > 0, m < 0, True, p),
        _m("CMF", "cmf>th", f"CMF>{p['th']} / <0", m > p["th"], m < 0, True, p),
        _m("CMF", "cross0", "CMF 0 상향/하향 돌파", C.cross_up(m, 0), C.cross_down(m, 0), False, p),
        _m("CMF", "cmf>0.10", "CMF>0.10 / <0", m > 0.10, m < 0, False, p),
    ]
    return out


# ------------------------------------------------------------------- 20. Volume
def fam_volume(D, p=None):
    p = {"sma": 20, "spike": 1.5, **(p or {})}
    c, v = D.c, D.v
    vs = C.sma(v, p["sma"])
    vw = C.vwma(c, v, p["sma"])
    up = c > D.o
    out = [
        _m("Volume", "vwma", f"종가>VWMA({p['sma']})", c > vw, c < vw, True, p),
        _m("Volume", "vol_sma", f"거래량>SMA{p['sma']}", v > vs, v < vs, True, p),
        _m("Volume", "spike_up", f"거래량 {p['spike']}배 & 양봉 / 거래량 평균 이탈", (v > p["spike"] * vs) & up, v < vs, False, p),
        _m("Volume", "spike2_up_red", "거래량 2배 & 양봉 / 음봉", (v > 2.0 * vs) & up, ~up, False, p),
        _m("Volume", "vol_rise_up", "거래량 증가 & 양봉 / 음봉", (v > C.shift(v, 1)) & up, ~up, False, p),
    ]
    return out


# ------------------------------------------------------------------- 21. VWAP (rolling)
def fam_vwap(D, p=None):
    p = {"n": 20, "n2": 30, **(p or {})}
    c = D.c
    w20 = C.vwap(D.h, D.l, c, D.v, p["n"])
    w30 = C.vwap(D.h, D.l, c, D.v, p["n2"])
    rise = np.concatenate([[False], w20[1:] > w20[:-1]])
    out = [
        _m("VWAP", "close>vwap", f"종가>롤링VWAP({p['n']})", c > w20, c < w20, True, p),
        _m("VWAP", "close>vwap30", f"종가>롤링VWAP({p['n2']})", c > w30, c < w30, True, p),
        _m("VWAP", "close>vwap&rise", f"종가>VWAP{p['n']} & 상승", (c > w20) & rise, c < w20, False, p),
    ]
    return out


# ------------------------------------------------------------------- 22. Bollinger
def fam_boll(D, p=None):
    p = {"n": 20, "k": 2.0, **(p or {})}
    c = D.c
    mid, up, lo = C.bollinger(c, p["n"], p["k"])
    out = [
        _m("Bollinger", "upper_break", f"종가>상단({p['n']},{p['k']}σ) / 중단 이탈", c > up, c < mid, True, p),
        _m("Bollinger", "lower_rev", "종가<하단(평균회귀) / 중단 도달", c < lo, c > mid, True, p),
        _m("Bollinger", "mid_state", f"종가>{p['n']}일 중단", c > mid, c < mid, False, p),
        _m("Bollinger", "upper_lower", "종가>상단 / 종가<하단", c > up, c < lo, False, p),
        _m("Bollinger", "lower_rev_upper", "종가<하단 / 상단 도달", c < lo, c > up, False, p),
        _m("Bollinger", "lower_cross_rev", "하단 하향 후 회복(상향 돌파) / 중단 도달", C.cross_up(c, lo), c > mid, False, p),
    ]
    return out


FAMILIES = {
    "SMA": fam_sma, "EMA": fam_ema, "KAMA": fam_kama, "Supertrend": fam_supertrend,
    "Ichimoku": fam_ichimoku, "Donchian": fam_donchian, "Keltner": fam_keltner,
    "HeikinAshi": fam_heikin, "PSAR": fam_psar, "RSI": fam_rsi, "Stochastic": fam_stoch,
    "CCI": fam_cci, "WilliamsR": fam_williams, "ROC": fam_roc, "MACD": fam_macd,
    "ADX": fam_adx, "OBV": fam_obv, "MFI": fam_mfi, "CMF": fam_cmf, "Volume": fam_volume,
    "VWAP": fam_vwap, "Bollinger": fam_boll,
}
FAMILY_ORDER = list(FAMILIES.keys())

# 이웃 파라미터 안정성 검증용: 가족별 (파라미터명, 이웃값 리스트)
KNOBS = {
    "SMA": {"short": [18, 22], "mid": [45, 55], "long": [180, 220]},
    "EMA": {"fast": [11, 13], "slow": [24, 28], "mid": [19, 23], "mid_long": [45, 55]},
    "KAMA": {"n": [9, 11], "slow": [25, 35]},
    "Supertrend": {"period": [9, 11], "mult": [2.7, 3.3], "period2": [6, 8], "mult2": [1.8, 2.2]},
    "Ichimoku": {"kijun": [24, 28], "senkou": [48, 56], "disp": [25, 27]},
    "Donchian": {"n1": [18, 22], "n2": [50, 60], "n3": [90, 110]},
    "Keltner": {"n": [18, 22], "atr_n": [9, 11], "mult": [1.8, 2.2]},
    "HeikinAshi": {"bull": [1, 3]},
    "PSAR": {"step": [0.018, 0.022]},
    "RSI": {"n": [12, 16], "lo": [25, 35], "hi": [65, 75]},
    "Stochastic": {"k": [12, 16], "smooth": [2, 4], "d": [2, 4]},
    "CCI": {"n": [18, 22], "th": [90, 110]},
    "WilliamsR": {"n": [12, 16]},
    "ROC": {"n": [9, 11], "n2": [19, 23], "th": [4.0, 6.0]},
    "MACD": {"fast": [11, 13], "slow": [24, 28], "sig": [8, 10]},
    "ADX": {"n": [12, 16], "th": [20, 30]},
    "OBV": {"sma": [18, 22], "brk": [18, 22], "slope": [4, 6]},
    "MFI": {"n": [12, 16], "lo": [15, 25], "hi": [75, 85]},
    "CMF": {"n": [18, 22], "th": [0.03, 0.07]},
    "Volume": {"sma": [18, 22], "spike": [1.3, 1.7]},
    "VWAP": {"n": [18, 22], "n2": [27, 33]},
    "Bollinger": {"n": [18, 22], "k": [1.8, 2.2]},
}


def build_all_modes(D, family_params=None):
    """모든 가족의 모드 리스트. family_params: {family: {knob: value}} 로 일부 가족 파라미터 덮어쓰기."""
    out = []
    family_params = family_params or {}
    for fam in FAMILY_ORDER:
        out.extend(FAMILIES[fam](D, family_params.get(fam)))
    return out
