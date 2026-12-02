#!/usr/bin/env python3
"""国内商品期权价格阈值 → Telegram 推送（新浪 OptionService）"""
import json, os, sys, time, requests

# ===== 配置 =====
BOT_TOKEN = os.getenv("TG_BOT_TOKEN", "")
CHAT_ID = os.getenv("TG_CHAT_ID", "")
EXCHANGE = os.getenv("EXCHANGE", "shfe")        # dce 大商所 / czce 郑商所 / shfe 上期所 / gfex 广期所
PRODUCT = os.getenv("PRODUCT", "rb_o")          # 新浪品种代码，螺纹钢期权 rb_o
PINZHONG = os.getenv("PINZHONG", "rb2705")      # 标的合约
CONTRACT = os.getenv("CONTRACT", "rb2705C3050") # 监控的期权合约
OP = os.getenv("OP", ">=")                     # >= 涨到 / <= 跌到
THRESHOLD = float(os.getenv("THRESHOLD", "80"))
FIELD = os.getenv("FIELD", "last")             # last 最新价 / bid 买一价 / ask 卖一价
FIELD_CN = {"last": "最新价", "bid": "买价", "ask": "卖价"}.get(FIELD, FIELD)
STATE = os.getenv("STATE_FILE", "state.json")
# ================

URL = "https://stock.finance.sina.com.cn/futures/api/openapi.php/OptionService.getOptionData"
COLS = ["bid_vol", "bid", "last", "ask", "ask_vol", "oi", "chg_pct"]  # 看涨行多一列行权价，最后一列是合约代码

def fetch_chain():
    r = requests.get(URL, params={"type": "futures", "product": PRODUCT,
                                  "exchange": EXCHANGE, "pinzhong": PINZHONG},
                     headers={"Referer": "https://finance.sina.com.cn",
                              "User-Agent": "Mozilla/5.0"}, timeout=10)
    data = r.json()["result"]["data"]
    rows = data.get("up", []) + data.get("down", [])
    return {row[-1]: dict(zip(COLS, row[:7]), code=row[-1]) for row in rows}

def send_tg(text):
    r = requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                      json={"chat_id": CHAT_ID, "text": text}, timeout=10)
    return r.json().get("ok", False)

def load_state():
    try: return json.load(open(STATE))
    except Exception: return {}

def main():
    q = fetch_chain().get(CONTRACT)
    if not q:
        print("合约不存在:", CONTRACT); return 1
    try:
        price = float(q[FIELD])
    except (ValueError, KeyError):
        print(CONTRACT, FIELD_CN, "暂无报价，跳过"); return 0
    if price <= 0:
        print(CONTRACT, FIELD_CN, "暂无报价，跳过"); return 0
    hit = price >= THRESHOLD if OP == ">=" else price <= THRESHOLD
    st = load_state()
    today = time.strftime("%Y-%m-%d")
    print(f"{CONTRACT} {FIELD_CN} {price} 最新 {q['last']} 买 {q['bid']} 卖 {q['ask']} 持仓 {q['oi']} 触发={hit}")
    key = f"{CONTRACT}|{FIELD}|{OP}|{THRESHOLD}"
    if hit and st.get(key) != today:
        msg = (f"【期权告警】{CONTRACT}\n{FIELD_CN} {price}（{OP} {THRESHOLD}）  最新 {q['last']}\n"
               f"买 {q['bid']} / 卖 {q['ask']}  涨跌 {q['chg_pct']}%  持仓 {q['oi']}")
        if send_tg(msg):
            st[key] = today
            json.dump(st, open(STATE, "w"))
            print("已推送")
    return 0

if __name__ == "__main__":
    sys.exit(main())
