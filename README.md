# PT 站点批量签到工具

自动批量签到 NexusPHP 系 PT 站点，支持 Cloudflare 绕过、签到状态检测、魔力值提取。

## 特性

- 🔄 批量自动签到多个 PT 站点
- 🛡️ Cloudflare 5s 盾自动绕过（基于 Scrapling StealthyFetcher）
- 📊 签到结果报告（成功/已签/Cookie 过期/CF 拦截等）
- 🔧 站点管理（添加/删除/启用/禁用/更新 Cookie）
- 📋 提取 UID 和当日魔力值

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
  already_text: 已经签到过了       # 已签到的页面提示文字
  success_text: 签到成功           # 签到成功的页面提示文字
  enabled: true                   # 是否启用
```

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

# 输出 JSON 格式结果
python checkin.py json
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
| 👆 need_click | 需要手动点击签到 |

## 自动化（Cron）

```bash
# 每天 9:35 自动签到
35 9 * * * cd /path/to/pt-checkin && python checkin.py run >> /var/log/pt-checkin.log 2>&1
```

## 项目结构

```
pt-checkin/
├── checkin.py           # 核心签到模块
├── config.yaml.example  # 配置模板
├── config.yaml          # 实际配置（git 忽略）
├── README.md
└── .gitignore
```

## License

MIT
