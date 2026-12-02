# option-alert
国内商品期权价格阈值告警 → Telegram。行情源：新浪 OptionService。
- 由外部定时平台（cron-job.org）调用 workflow_dispatch 触发，仓库内不设 schedule。
- Secrets：TG_BOT_TOKEN、TG_CHAT_ID。
- 可选 Variables：EXCHANGE、PRODUCT、PINZHONG、CONTRACT、OP、THRESHOLD（不设则用默认 rb2705C3050 >= 80）。
- state.json 记录当日已推送合约，避免重复告警。
