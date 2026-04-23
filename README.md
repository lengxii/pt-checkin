# PT 站点批量签到工具

自动批量签到 NexusPHP 系 PT 站点，支持 Cloudflare 绕过、并行签到、自动表单提交。

## 特性

- 🔄 **并行签到** — 多站同时执行（默认 2 并发），大幅缩短总耗时
- 🛡️ Cloudflare 5s 盾 / Turnstile 自动绕过（基于 Scrapling StealthyFetcher）
- 🖱️ **自动表单提交** — 检测签到按钮后自动 POST 提交，无需手动操作
- 🔁 **智能重试** — 失败自动重试（最多 3 次，递增延时），覆盖 CF 拦截/网络异常
- 📊 签到结果报告（成功/已签/Cookie 过期/CF 拦截等）
- 🔧 完整站点管理 CLI（添加/删除/启用/禁用/更新 Cookie/查看状态）
- 📋 提取 UID 和当日魔力值
- 📝 每日日志持久化（`logs/YYYY-MM-DD.log`）

## 依赖

- Python 3.10+
- [Scrapling](https://github.com/D4Vinci/Scrapling)（带 StealthyFetcher）
- PyYAML

```bash
pip install scrapling[all] pyyaml
# 或
uv pip install scrapling[all] pyyaml
```

## 快速开始

```bash
# 1. 复制配置文件
cp config.yaml.example config.yaml

# 2. 编辑配置，填入你的站点信息和 cookies
vim config.yaml

# 3. 运行签到
python checkin.py run
```

## 配置说明

`config.yaml` 格式：

```yaml
sites:
- name: HDHome                    # 站点名称
  domain: hdhome.org              # 域名
  attendance_url: https://hdhome.org/attendance.php  # 签到页面 URL
  cookies: c_secure_uid=xxx; c_secure_pass=xxx       # Cookie 字符串
  enabled: true                   # 是否启用
```

可选字段（已有默认值，大多数站点无需配置）：
- `already_text` — 已签到页面提示文字（默认：`已经签到过了`）
- `success_text` — 签到成功页面提示文字（默认：`签到成功`）

### 获取 Cookie

1. 浏览器登录 PT 站点
2. F12 → Network → 刷新页面 → 复制任意请求的 Cookie 头
3. 粘贴到 config.yaml 的 `cookies` 字段

## 使用

```bash
# 执行签到
python checkin.py run

# 列出所有站点
python checkin.py list

# 查看上次签到状态
python checkin.py status

# 更新某个站点的 cookie
python checkin.py cookie hdhome.org "c_secure_uid=xxx; c_secure_pass=xxx"

# 启用/禁用站点
python checkin.py enable hdhome.org
python checkin.py disable ourbits.club

# 添加新站点
python checkin.py add HDHome hdhome.org https://hdhome.org/attendance.php "c_secure_uid=xxx"

# 删除站点
python checkin.py remove hdhome.org
```

## 签到状态说明

| 状态 | 含义 |
|------|------|
| ✅ success | 签到成功 |
| ☑️ already | 今日已签到 |
| 🔑 cookie_expired | Cookie 过期，需更新 |
| 🛡️ cf_blocked | Cloudflare 拦截 |
| ❌ error | 签到异常 |
| ⏭️ skipped | 站点已禁用 |
| 👆 need_click | 需要手动签到（自动提交未成功） |

## 自动化（Cron）

```bash
# 每天 9:35 自动签到（日志自动写入 logs/ 目录）
35 9 * * * cd /path/to/pt-checkin && python checkin.py run
```

## 项目结构

```
pt-checkin/
├── checkin.py           # 核心签到模块
├── config.yaml.example  # 配置模板
├── config.yaml          # 实际配置（git 忽略，含 cookies）
├── logs/                # 每日签到日志（git 忽略）
├── last_results.json    # 上次签到结果（git 忽略）
├── README.md
└── .gitignore
```

## License

MIT
