# 多平台极速价差对冲 · 多合一版 (`arb-bot-duo-he-yi`)

基于 [`a3165458/arb-bot`](https://github.com/a3165458/arb-bot) 的 **「3. 实时高频价差监控 & 自动交易」** 核心引擎深度封装，剔除了全市场资金费率榜等无关功能，新增 **可视化打勾选择对冲平台**、**AES-256-GCM 静态加密网页凭据库**、**多账号切换**、**有序退出/一键全平/解除熔断按钮** 与 **HTTPS 安全中文控制面板**。

---

## 一键安装（Ubuntu / Debian `x86_64`）

```bash
sudo apt update && sudo apt install -y git && git clone https://github.com/Tttyyyy361/arb-bot-duo-he-yi.git && cd arb-bot-duo-he-yi && ./install.sh
```

> - **默认端口**：`8920`（HTTPS 自签证书 + 随机强密码），与旧版 `8910` (`hedgebot`) 互不冲突、可同机共存。
> - 安装完成后，请在云服务器安全组/防火墙放行 TCP **`8920`** 端口。
> - 首次打开浏览器会提示自签证书警告，点「高级 → 继续访问」并输入终端打印的登录密码即可进入。

---

## 支持打勾自由组合的 11 个对冲平台

**主力对冲平台（8 家 · 成熟可两两自动组队）**：
- **Lighter RH**（Robinhood Chain，0 手续费，27ms WS 成交推送确认）
- **Entropy (HL-io)**（美股 / Pre-IPO 1 折 Growth，支持 `bbo` 顶档极速行情与返佣折算）
- **trade.xyz (HL-xyz)**（美股 / 商品 / 外汇，与 Entropy 共用 HL 钱包私钥）
- **Lighter 主网**（chain 304，0 手续费，与 RH 同时勾选时须使用不同的 API Key Index）
- **Arcus**（Robinhood Chain 订单簿永续，USDG 保证金）
- **Binance（币安）**（TradFi 美股/商品永续，支持吃单及 Post-Only 只挂单 Maker 模式）
- **Bitget**（UTA 统一账户 / 经典合约，美股休市自动停开平）
- **MEXC（抹茶）**（TradFi 美股永续自动对齐）

**扩展平台（3 家 · 按需勾选启用）**：
- **Hyperliquid 主站**（与 Entropy / trade.xyz 共用 HL 密钥）
- **Gate.io**
- **Aster DEX**

---

## 首次使用 3 步走

1. **打勾选择对冲平台**：在「① 选择对冲平台」里勾上你想对冲的 2 个或多个平台（可单独勾选/取消任意配对组合），下方会自动只弹出这些平台需要填写的 API 密钥输入框。
2. **填写密钥并连接实盘**：填完后点「保存勾选平台与密钥」→ 确认无误点「开启实盘账户连接」。所有私钥仅以 **AES-256-GCM 密文**存于 `data/profiles.json`（主密钥 `data/.master.key`，权限 `0600`），磁盘绝无明文 `.env`。
3. **调参数并开启自动交易**：在「② 自动交易策略参数」里设置单腿金额、杠杆、触发净利门槛（旁有实时 `bp` 换算）、信号保持秒数、同时最多几单与退出规则，点击顶部「开启自动交易」即可。想慢慢退出时点「有序退出」，停止开新单并由后台自动平掉现有仓位。

---

## 常用运维命令

| 操作 | 命令 |
| --- | --- |
| 升级到最新版本 | `cd arb-bot-duo-he-yi && git pull && ./install.sh` |
| 重置面板登录密码 | `./install.sh --reset-password` |
| 查看实时日志 | `sudo journalctl -u arb-duo -f` |
| 重启服务 | `sudo systemctl restart arb-duo` |
| 卸载服务（保留数据） | `./install.sh --uninstall` |
| 指定其他端口安装 | `./install.sh --port 8925` |

> ⚠️ **风险提示**：永续合约与跨所套利存在市场波动、滑点、接口延迟与单腿回滚风险。请先用纸面模式和小额资金验证各平台 API 权限与白名单（**切勿开启提现权限**）。
