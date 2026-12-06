#!/usr/bin/env python3
"""行情阈值 → Telegram 推送。支持商品期权（新浪 OptionService）和 A 股股票/ETF（新浪 hq）。
规则写在 rules.json（列表），没有该文件时用环境变量单条规则（兼容旧版）。"""
import html, json, os, sys, time, requests

BOT_TOKEN = os.getenv("TG_BOT_TOKEN", "")
CHAT_ID = os.getenv("TG_CHAT_ID", "")
STATE = os.getenv("STATE_FILE", "state.json")
RULES_FILE = os.getenv("RULES_FILE", "rules.json")
UA = {"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"}
FIELD_CN = {"last": "最新价", "bid": "买价", "ask": "卖价"}

OPT_URL = "https://stock.finance.sina.com.cn/futures/api/openapi.php/OptionService.getOptionData"
OPT_COLS = ["bid_vol", "bid", "last", "ask", "ask_vol", "oi", "chg_pct"]
_cache = {}

def quote_option(r):
    k = (r["exchange"], r["product"], r["pinzhong"])
    if k not in _cache:
        resp = requests.get(OPT_URL, params={"type": "futures", "product": r["product"],
                            "exchange": r["exchange"], "pinzhong": r["pinzhong"]}, headers=UA, timeout=10)
        d = resp.json()["result"]["data"]
        _cache[k] = {row[-1]: dict(zip(OPT_COLS, row[:7])) for row in d.get("up", []) + d.get("down", [])}
    q = _cache[k].get(r["code"])
    if not q: return None, ""
    return q, f"行情：买 {q['bid']} / 卖 {q['ask']}｜最新 {q['last']}｜涨跌 {q['chg_pct']}%｜持仓 {q['oi']}"

def quote_stock(r):
    # code 如 sh513500 / sz159612；ETF 额外取新浪盘中估值 fu_xxxxxx
    num = r["code"][2:]
    t = requests.get(f"https://hq.sinajs.cn/list={r['code']},fu_{num}", headers=UA, timeout=10).content.decode("gbk")
    parts = t.split(";")
    f = parts[0].split('"')[1].split(",")
    if len(f) < 32: return None, ""
    prev = float(f[2]) or 1
    last = float(f[3])
    q = {"name": f[0], "last": f[3], "bid": f[11], "ask": f[21]}
    lines = [f"行情：{f[3]}｜涨跌 {(last - prev) / prev * 100:+.2f}%（{last - prev:+.3f}）｜买 {f[11]} / 卖 {f[21]}｜今日高 {f[4]} / 低 {f[5]}"]
    etf = []
    try:
        g = parts[1].split('"')[1].split(",")
        nav = float(g[2])
        if nav > 0:
            prem = (last / nav - 1) * 100
            q["premium"] = prem
            etf.append(f"估算净值 {nav:g}（按美股收盘估算，{g[1][:5]}，非实时IOPV）｜估算溢价率 {prem:+.1f}%")
            if r.get("futures_adjust"):
                # 用标普500期货 ES 自上一结算（≈美股常规收盘，北京 05:00）以来的涨跌修正净值；汇率未修正
                try:
                    e = requests.get("https://hq.sinajs.cn/list=hf_ES", headers=UA, timeout=10).content.decode("gbk").split('"')[1].split(",")
                    es, settle = float(e[0]), float(e[7])
                    from datetime import datetime
                    t_es = datetime.strptime(f"{e[12]} {e[6]}", "%Y-%m-%d %H:%M:%S")
                    t_nav = datetime.strptime(f"{g[7]} {g[1][:5]}", "%Y-%m-%d %H:%M")
                    # 只有 ES 已进入估值之后的新交易时段（北京 06:00/07:00 重开）才修正，避免重复计入
                    if es > 0 and settle > 0 and (t_es - t_nav).total_seconds() > 70 * 60:
                        chg = es / settle - 1
                        nav2 = nav * (1 + chg)
                        prem2 = (last / nav2 - 1) * 100
                        q["premium_static"] = prem
                        q["premium"] = prem2
                        etf.append(f"期货修正净值 {nav2:.4f}（ES {chg * 100:+.2f}%，汇率未修正）｜修正溢价率 {prem2:+.1f}%（分档用此值）")
                except Exception: pass
    except Exception: pass
    amt = float(f[9])
    if amt > 0: etf.append(f"成交额 {amt / 1e8:.2f}亿")
    if etf: lines.append("ETF：" + "｜".join(etf))
    q["time"] = f"{f[30]} {f[31]}"
    return q, "\n".join(lines)

# 溢价分档（Lei 2026-12-07 定）
ZONES = [
    ("discount", lambda p: p < 0, "🟢 折价：优质加仓窗口，以低于资产真实价值的价格买入", "折价（<0）"),
    ("normal", lambda p: p < 2, "🔵 溢价 <2%：正常分批建仓区间", "0~2%"),
    ("small", lambda p: p <= 5, "🟡 溢价 2%~5%：只做小额/定投，单笔仓位严格限制", "2%~5%"),
    ("avoid", lambda p: True, "🔴 溢价 >5%：不碰，不在这个位置建立新头寸", ">5%"),
]
RANK = {z[0]: i for i, z in enumerate(ZONES)}
LABEL = {z[0]: z[3] for z in ZONES}
HYST = 0.3  # 降档（往低风险档走）需越过边界 0.3 个百分点；升档即时
PRICE_CONCL = {
    "avoid": "价格到了，但溢价高，不构成买入信号",
    "small": "价格到了，但溢价 2%~5%，只做小额/定投",
    "normal": "价格到了，溢价 <2%，可正常分批建仓",
    "discount": "价格到了，且折价，优质加仓窗口",
}

def premium_zone(p):
    for k, f, txt, _ in ZONES:
        if f(p): return k, txt

def zone_with_hyst(p, prev):
    k = premium_zone(p)[0]
    if prev not in RANK or RANK[k] >= RANK[prev]:
        return k
    k2 = premium_zone(p + HYST - 1e-9)[0]  # 往低风险档走：要多回落 0.3
    return k2 if RANK[k2] < RANK[prev] else prev

def load_rules():
    if os.path.exists(RULES_FILE):
        return json.load(open(RULES_FILE))
    return [{"type": "option", "exchange": os.getenv("EXCHANGE", "shfe"), "product": os.getenv("PRODUCT", "rb_o"),
             "pinzhong": os.getenv("PINZHONG", "rb2705"), "code": os.getenv("CONTRACT", "rb2705C3050"),
             "field": os.getenv("FIELD", "last"), "op": os.getenv("OP", ">="),
             "threshold": float(os.getenv("THRESHOLD", "80"))}]

def in_session(r):
    """rule 的 sessions 如 ["09:30-11:30","13:00-15:00"]；没写则不限制。周末不运行。"""
    if time.localtime().tm_wday >= 5: return False
    ss = r.get("sessions")
    if not ss: return True
    now = time.strftime("%H:%M")
    return any(a <= now <= b for a, b in (x.split("-") for x in ss))

def build_msg(r, q, field, op, th, price, extra):
    fc = FIELD_CN.get(field, field)
    gap = price - th
    if abs(gap) < 1e-9: rel = "已触及阈值"
    else: rel = f"比阈值{'低' if gap < 0 else '高'} {abs(gap):g}，{abs(gap) / th * 100:.1f}%"
    word = "跌到" if op == "<=" else "涨到"
    ts = q.get("time") or time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 8 * 3600))
    return (f"🔔 <b>价格告警｜{html.escape(r.get('name') or r['code'])}</b>\n"
            f"触发：{fc} <b>{price:g}</b> {'≤' if op == '<=' else '≥'} {th:g}（{word}目标价，{rel}）\n"
            f"{html.escape(extra)}\n"
            f"时间：{ts}｜当天只提醒一次")

def send_tg(text):
    r = requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                      json={"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"}, timeout=10)
    return r.json().get("ok", False)

def main():
    try: st = json.load(open(STATE))
    except Exception: st = {}
    today = time.strftime("%Y-%m-%d")
    changed = False
    for r in load_rules():
        if r.get("enabled") is False: continue
        if not in_session(r):
            print(r["code"], "非交易时段，跳过"); continue
        field, op, th = r.get("field", "last"), r.get("op", ">="), float(r["threshold"])
        try:
            q, extra = (quote_option if r.get("type") == "option" else quote_stock)(r)
        except Exception as e:
            print(r["code"], "取数失败:", e); continue
        if not q:
            print(r["code"], "未找到"); continue
        try: price = float(q[field])
        except (ValueError, KeyError): price = 0
        if price <= 0:
            print(r["code"], FIELD_CN.get(field, field), "暂无报价，跳过"); continue
        if r.get("premium_zones") and "premium" in q:
            pkey = f"{r['code']}|zone"
            prev = st.get(pkey)
            zk = zone_with_hyst(q["premium"], prev)
            ztxt = next(z[2] for z in ZONES if z[0] == zk)
            if prev != zk:
                ts = q.get("time", "")
                if prev in RANK:
                    mv = f"{LABEL[prev]} → {LABEL[zk]}（{'上穿' if RANK[zk] > RANK[prev] else '回落'}）"
                else:
                    mv = f"首次记录：{LABEL[zk]}"
                zmsg = (f"📊 <b>溢价分档变化｜{html.escape(r.get('name') or r['code'])}</b>\n"
                        f"档位：{mv}\n当前估算溢价率 <b>{q['premium']:+.1f}%</b>\n{ztxt}\n{html.escape(extra)}\n时间：{ts}")
                if send_tg(zmsg):
                    st[pkey] = zk; changed = True
                    print("已推送溢价分档", zk)
        hit = price >= th if op == ">=" else price <= th
        print(f"{r['code']} {FIELD_CN.get(field, field)} {price} {op} {th} 触发={hit} | {extra}")
        key = f"{r['code']}|{field}|{op}|{th}"
        if hit and st.get(key) != today:
            if "premium" in q:
                zk = premium_zone(q["premium"])[0]
                extra += f"\n结论：{PRICE_CONCL[zk]}\n建议：" + premium_zone(q["premium"])[1]
            msg = build_msg(r, q, field, op, th, price, extra)
            if send_tg(msg):
                st[key] = today; changed = True
                print("已推送")
    if changed:
        json.dump(st, open(STATE, "w"), ensure_ascii=False)
    return 0

if __name__ == "__main__":
    sys.exit(main())
