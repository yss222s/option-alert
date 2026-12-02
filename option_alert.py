#!/usr/bin/env python3
"""行情阈值 → Telegram 推送。支持商品期权（新浪 OptionService）和 A 股股票/ETF（新浪 hq）。
规则写在 rules.json（列表），没有该文件时用环境变量单条规则（兼容旧版）。"""
import json, os, sys, time, requests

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
    return q, f"买 {q['bid']} / 卖 {q['ask']}  涨跌 {q['chg_pct']}%  持仓 {q['oi']}"

def quote_stock(r):
    # code 如 sz159612 / sh510300
    t = requests.get(f"https://hq.sinajs.cn/list={r['code']}", headers=UA, timeout=10).content.decode("gbk")
    f = t.split('"')[1].split(",")
    if len(f) < 10: return None, ""
    prev = float(f[2]) or 1
    q = {"name": f[0], "last": f[3], "bid": f[6], "ask": f[7]}
    chg = (float(f[3]) - prev) / prev * 100
    return q, f"{f[0]}  买 {f[6]} / 卖 {f[7]}  涨跌 {chg:+.2f}%  最高 {f[4]} 最低 {f[5]}"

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

def send_tg(text):
    r = requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                      json={"chat_id": CHAT_ID, "text": text}, timeout=10)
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
        hit = price >= th if op == ">=" else price <= th
        print(f"{r['code']} {FIELD_CN.get(field, field)} {price} {op} {th} 触发={hit} | {extra}")
        key = f"{r['code']}|{field}|{op}|{th}"
        if hit and st.get(key) != today:
            msg = (f"【价格告警】{r.get('name') or r['code']}\n"
                   f"{FIELD_CN.get(field, field)} {price}（{op} {th}）  最新 {q['last']}\n{extra}")
            if send_tg(msg):
                st[key] = today; changed = True
                print("已推送")
    if changed:
        json.dump(st, open(STATE, "w"), ensure_ascii=False)
    return 0

if __name__ == "__main__":
    sys.exit(main())
