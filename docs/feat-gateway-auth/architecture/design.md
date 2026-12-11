# General-KB 外部统一网关认证与反向代理接入设计

> **特性目录**：`feat-gateway-auth`  
> **核心定位**：为 `general-kb` 建立一套**完全网关无关（Gateway-Agnostic）的外部统一认证与反向代理接入协议**。无论上游是自研网关、Nginx `auth_request`、Traefik `ForwardAuth`、APISIX、Kong、Authelia、Authentik 还是企业 API 网关，只要按本协议透传身份头并满足反代要求，即可实现**单点登录、双边零耦合**；同时 100% 保留 `general-kb` 脱离网关独立运行（`AUTH_MODE=local`）的能力。

---

## 1. 设计目标与解耦边界

1. **双边零耦合**：`general-kb` **不感知**上游网关的登录页、Cookie 名称、JWT 密钥、Session 存储或用户数据库；上游网关也**不感知** `general-kb` 的 `auth.db`、会话表或知识库权限逻辑。
2. **可插拔认证模式**：通过 `.env` 的 `AUTH_MODE=local | gateway` 一键切换：
   - `local`（默认）：使用 `general-kb` 自带的 `auth.db` 登录与账号管理体系，独立部署开箱即用；
   - `gateway`：将认证与账号生命周期完全托管给外部统一网关，通过标准 HTTP 身份头识别用户与角色。
3. **适配异构网关的 Header 映射**：内置业界最通用的默认身份头名，同时支持通过环境变量自定义 Header 映射与管理员角色匹配规则（兼容 `Remote-User`、`X-Forwarded-User`、`X-Auth-Request-User` 等常见网关约定）。

---

## 2. 架构路线对比与选型决议

| 方案 | 原理 | 通用性与耦合度 | 结论 |
| :--- | :--- | :--- | :---: |
| **路线 A（采纳）：Forward-Auth 身份头协议 + 可配置 Header 映射** | 网关完成统一认证后，通过标准 HTTP Header + 防伪共享密钥将用户身份透传给 `general-kb` | **零耦合、最通用**；原生兼容 Nginx `auth_request` / Traefik / APISIX / Authelia / 自研网关 | **✅ 采纳** |
| 路线 B：下游共享密钥直接验网关 JWT / Cookie | `general-kb` 直接解析特定网关签发的 Token | 紧耦合特定网关 Token 结构，且容易绕过网关实时封禁态 | ❌ 淘汰 |
| 路线 C：内置 OAuth2 / OIDC 客户端 | 下游与 IdP 走完整授权码流程 | 跨公网标准，但对局域网与轻量网关接入成本偏高（后续可作为 `AUTH_MODE=oidc` 扩展，不阻塞当前协议） | ⏸ 远期可选 |

---

## 3. 总体架构与端到端流转

```mermaid
flowchart LR
    U["用户浏览器"] -->|"HTTP / HTTPS"| GW["任意外部统一网关<br/>(Nginx / Traefik / APISIX / Authelia / 自研)"]
    GW -->|"1. 统一认证与封禁校验"| IDP["网关认证服务 / IdP"]
    IDP -->|"2. 校验通过"| GW

    GW -->|"3a. 问答入口 (如 /kb/ · SSE 无缓冲)<br/>覆写注入身份头 + X-Gateway-Secret"| AGT["general-kb · kb-agent<br/>:8090 (/chat)"]
    GW -->|"3b. 管理入口 (如 /kb-admin/)<br/>覆写注入身份头 + X-Gateway-Secret"| SRV["general-kb · kb-server<br/>:8088 (/admin)"]

    AGT -->|"内网 MCP 检索 + 热配置拉取"| SRV
    MCP["外部 MCP 客户端<br/>(Claude / Codex / agy)"] -.->|"内网直连 :8088/mcp/sse<br/>免网关登录拦截"| SRV
```

```mermaid
sequenceDiagram
    participant B as "浏览器"
    participant G as "外部统一网关"
    participant KB as "general-kb (kb-agent / kb-server)"

    B->>G: "访问业务路径 (携带网关自身登录态)"
    G->>G: "统一鉴权 + 账号启停状态校验"
    alt "认证通过"
        G->>KB: "反代请求 (强制覆写身份头 + 附带 X-Gateway-Secret)"
        KB->>KB: "校验 Secret (+ 可选网关 IP) -> 映射内存用户 gw:<uid>"
        alt "访问管理接口且非管理员角色"
            KB-->>G: "403 Forbidden (无管理员权限)"
            G-->>B: "前端展示无权限提示"
        else "鉴权通过"
            KB-->>G: "200 业务响应 / SSE 流式输出"
            G-->>B: "实时透传响应 (免二次登录)"
        end
    else "未登录 / 令牌失效 / 账号已禁用"
        G-->>B: "302 跳转网关登录页 或 401"
    end
```

---

## 4. 外部网关接入标准协议（Gateway Integration Contract）

任何外部网关只需满足以下 **三项契约**，即可无缝接入 `general-kb`：

### 4.1 身份透传 Header 契约

| 语义 | 默认 Header 名 | 可配置环境变量（适配异构网关） | 必填 | 格式与说明 |
| :--- | :--- | :--- | :---: | :--- |
| **用户唯一标识** | `X-Auth-User-Id` | `GATEWAY_HEADER_USER_ID` | **是** | 网关侧稳定不变的用户 ID（如 `"1001"`、UUID 或唯一用户名）；若网关仅提供用户名，可与用户名头指向同一 Header |
| **登录用户名 / 展示名** | `X-Auth-User` | `GATEWAY_HEADER_USERNAME` | **是** | 用于界面展示（如 `"willis"`）；若含非 ASCII 字符建议 URL 编码 |
| **用户角色 / 组** | `X-Auth-Role` | `GATEWAY_HEADER_ROLE` | 否 | 单值（`"admin"`）或逗号分隔多值（`"admin,editor"`）；命中 `GATEWAY_ADMIN_ROLES`（默认 `"admin"`）即授予管理员权限，否则为普通成员 `member` |
| **网关防伪共享密钥** | `X-Gateway-Secret` | *(固定头名，值由 `GATEWAY_TRUST_SECRET` 配置)* | **是** | 32 位以上高熵随机字符串，防止局域网客户端绕过网关直连下游端口伪造身份头 |

> **网关侧强制安全要求**：网关在向 `general-kb` 转发请求前，**必须无条件覆写（或先清除再写入）上述所有身份头**，严禁将浏览器客户端自行传入的同名 Header 透传给下游。

### 4.2 反向代理与传输层契约

外部网关同时代理 `kb-agent (:8090)` 与 `kb-server (:8088)` 时，须满足以下传输要求：

| 代理目标 | 推荐挂载路径（可自定义） | 强制传输要求 |
| :--- | :--- | :--- |
| **`kb-agent` (`:8090`, 问答台)** | 根路径、独立子域名或任意子路径（如 `/kb/`，剥离前缀后转发至 `/`） | 1. **关闭响应缓冲**（SSE 流式打字机必选：`proxy_buffering off` / `flushInterval -1`）<br>2. **长连接超时 ≥ 300s**（适配本地大模型深度思考长回复）<br>3. HTTP/1.1 且清空 `Connection` 头 |
| **`kb-server` (`:8088`, 管理台)** | 独立子域名或任意子路径（如 `/kb-admin/`，剥离前缀后转发至 `/`；入口 `/kb-admin/admin`） | 1. **放宽请求体上限 ≥ 100MB**（保障大体积 PDF/EPUB 上传不触发 `413`）<br>2. 仅网关管理员访问，非管理员由 `kb-server` 返回 `403` |
| **MCP 端点 (`:8088/mcp/sse`)** | 建议内网直连，不走浏览器登录态拦截 | 若需经网关暴露，须配置独立放行策略或 Token 鉴权，**严禁对 MCP 请求返回 `302` 登录页重定向** |

### 4.3 下游标准用户映射规范（零同步、零写 `auth.db`）

`general-kb` 在 `AUTH_MODE=gateway` 下，直接在请求上下文中将透传头映射为内部统一用户对象，**不在 `auth.db` 建号或同步密码**：

```python
{
    "id": f"gw:{gw_user_id}",           # 独立命名空间前缀，与本地旧 user_id 物理隔离永不冲突
    "username": gw_username,
    "display_name": gw_username,
    "role": "admin" if is_admin else "member",
    "is_active": True,
    "must_change_password": False,      # 密码策略与首次改密完全托管给网关
    "auth_source": "gateway",
}
```

- `kb-agent` 的 `chat_sessions` 与 `user_profiles` 天然按 `user["id"]` 强隔离，无需改表结构；
- `kb-server` 的 `require_admin` 天然校验 `user["role"] == "admin"`，无需改业务路由。

---

## 5. `general-kb` 侧改造设计

### 5.1 新增静态配置项（`.env` & `.env.example`）

```env
# === 认证模式配置（修改后需重启 kb-server 与 kb-agent）===
AUTH_MODE=local                       # local（自带登录，默认） | gateway（信任外部统一网关）
GATEWAY_TRUST_SECRET=                 # 32+ 位防伪共享密钥（AUTH_MODE=gateway 时必填，留空拒绝启动或全拒 403）
TRUSTED_PROXY_IPS=                    # 可选：仅信任指定网关 IP（逗号分隔，如 192.168.1.112；留空则仅校验 Secret）

# 可选：异构网关 Header 与管理员角色自定义映射（以下为默认值）
# GATEWAY_HEADER_USER_ID=X-Auth-User-Id
# GATEWAY_HEADER_USERNAME=X-Auth-User
# GATEWAY_HEADER_ROLE=X-Auth-Role
# GATEWAY_ADMIN_ROLES=admin
```

### 5.2 后端认证抽象（`src/kb_common/gateway_auth.py`）

新增公共模块 `src/kb_common/gateway_auth.py`（被 `kb-server` 与 `kb-agent` 共同复用）：
- `get_auth_mode() -> Literal["local", "gateway"]`
- `extract_gateway_user(request: Request) -> dict[str, Any]`：
  1. 校验 `GATEWAY_TRUST_SECRET` 非空且与请求头 `X-Gateway-Secret` 恒定时间比对（`hmac.compare_digest`）一致，失败返回 `403`；
  2. 若配置了 `TRUSTED_PROXY_IPS`，校验直连客户端 IP 命中白名单，失败返回 `403`；
  3. 按可配置 Header 名读取 `uid`、`username`、`role`（缺失 `uid` 或 `username` 返回 `401`；对 `username` 自动做 `unquote` 兼容 UTF-8 编码）；
  4. 将 `role` 按逗号拆分并与 `GATEWAY_ADMIN_ROLES` 求交集，命中即 `admin`，否则 `member`。

接入点（仅 2 处极简分支，零侵入其余业务代码）：
- `src/kb_server/auth/deps.py` → `require_user()`：当 `get_auth_mode() == "gateway"` 时调用 `extract_gateway_user(request)`；
- `src/kb_agent/main.py` → `_get_authenticated_user()`：当 `get_auth_mode() == "gateway"` 时直接调用 `extract_gateway_user(request)`（不再远程回调 `kb-server/api/v1/auth/me`，减少一次内网 RTT）。

### 5.3 前端子路径自适应与 UI 精简（`chat.html` & `admin.html`）

1. **子路径自适应 `API_BASE`**：
   - `chat.html` 与 `admin.html` 统一通过 `const API_BASE = location.pathname.replace(/\/admin\/?$/, '').replace(/\/$/, '');` 计算挂载前缀，全部前端 `fetch` 统一走 `${API_BASE}/api/...`；
   - 无论直连根路径 `/`、独立子域名，还是任意子路径（如 `/kb/`、`/kb-admin/admin`），API 请求均 100% 准确命中，彻底杜绝 404。
2. **`ui-config` 下发 `auth_mode` 与条件渲染**：
   - `/api/v1/chat/ui-config` 与 `/api/v1/admin/ui-config` 返回 `"auth_mode": "local" | "gateway"`；
   - 当 `auth_mode === "gateway"` 时：
     - 自动跳过本地登录页与首次改密弹窗，页面加载直接拉取 `GET ${API_BASE}/api/v1/auth/me` 获取网关透传用户；
     - 普通用户访问管理台收到 `403` 时，展示清晰的无管理员权限提示页（而非弹出本地登录框）；
     - 隐藏本地「修改密码」「退出登录」与 `/admin` 中的「用户账号管理」Tab（账号与登出统一归外部网关管控）。

---

## 6. 安全威胁模型与存量数据迁移

| 威胁 / 边界场景 | 风险说明 | 防护与处理 |
| :--- | :--- | :--- |
| **绕过网关直连伪造身份头** | 局域网直连 `:8088` 并手工附带 `X-Auth-Role: admin` | 强校验 `X-Gateway-Secret`（`hmac.compare_digest`）+ 可选 `TRUSTED_PROXY_IPS` 双保险；生产建议同步配置宿主机防火墙仅放行网关 IP |
| **客户端经网关夹带同名头** | 浏览器请求自带 `X-Auth-Role: admin` 试图欺骗下游 | 协议强制要求网关使用覆写语义注入全部身份头 |
| **SSE 流式被缓冲或提前断连** | `/chat` 问答无打字机流式输出或长回复 60s 断流 | 网关对问答路径强制关闭缓冲并将读取超时设 ≥ 300s |
| **历史会话数据归属** | `gw:<uid>` 与原 `local` 模式的 `user_id` 隔离，旧记录默认不可见 | 保持物理隔离最安全；若需将某本地旧账号的历史会话/档案迁移至网关账号，执行一次性 SQL：<br>`UPDATE chat_sessions SET user_id='gw:<网关ID>' WHERE user_id='<旧ID>';`<br>`UPDATE user_profiles SET user_id='gw:<网关ID>' WHERE user_id='<旧ID>';` |

---

## 7. 实施拆分与验收标准

1. **Stage 1（`general-kb` 后端协议实现）**：新增 `src/kb_common/gateway_auth.py`，接入 `kb_server/auth/deps.py` 与 `kb_agent/main.py`，更新 `.env.example` 与单元测试（覆盖 `local` 无回归、`gateway` 正常/错 Secret/缺头/自定义 Header 名/多角色匹配/非 admin 403/IP 白名单）。
2. **Stage 2（`general-kb` 前端子路径与 `auth_mode` 适配）**：改造 `chat.html` 与 `admin.html` 的 `API_BASE` 拼接与 `gateway` 模式 UI 精简。
3. **Stage 3（网关接入验证）**：按附录 A 配置任意符合协议的外部网关（如自建 Nginx 网关），完成端到端联调验收：
   - 未登录访问受保护路径 → 网关拦截跳转登录；
   - 登录后访问问答台 → 免二次登录、SSE 流式实时输出、按网关 `uid` 独立隔离会话与档案；
   - 管理员访问管理台 → 正常热配置与上传大文件；普通用户访问管理台 → 返回 `403` 无权限页；
   - 绕过网关直连伪造 `X-Auth-Role: admin` → 无有效 `X-Gateway-Secret` 强制返回 `403`；
   - 切回 `AUTH_MODE=local` → 原有独立登录与账号管理 100% 正常无退化。

---

## 附录 A：常见网关按本协议接入配置范例

### A.1 Nginx (`auth_request` 模式，适用于自研 Nginx 网关如 `ng-gw`)

1. **认证子请求服务端**（`/api/auth/verify` 验证通过返回 `200` 时附带 3 个响应头）：
   ```text
   X-Auth-User-Id: <user.id>
   X-Auth-User: <user.username>
   X-Auth-Role: <user.role>
   ```
2. **Nginx 反代配置片段**：
   ```nginx
   # 1. 问答台（必须关闭缓冲以支持 SSE 流式输出）
   location /kb/ {
       auth_request /_auth;
       error_page 401 = @login_redirect;

       auth_request_set $gw_uid  $upstream_http_x_auth_user_id;
       auth_request_set $gw_user $upstream_http_x_auth_user;
       auth_request_set $gw_role $upstream_http_x_auth_role;

       proxy_set_header X-Auth-User-Id   $gw_uid;
       proxy_set_header X-Auth-User      $gw_user;
       proxy_set_header X-Auth-Role      $gw_role;
       proxy_set_header X-Gateway-Secret "${GATEWAY_TRUST_SECRET}";

       proxy_http_version 1.1;
       proxy_set_header Connection "";
       proxy_buffering off;
       proxy_cache off;
       proxy_read_timeout 300s;

       proxy_pass http://${KB_HOST_IP}:8090/;
       proxy_set_header Host $http_host;
       proxy_set_header X-Real-IP $remote_addr;
       proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
       proxy_set_header X-Forwarded-Proto $scheme;
   }
   location = /kb { return 301 /kb/; }

   # 2. 管理台（放宽文档上传体积）
   location /kb-admin/ {
       auth_request /_auth;
       error_page 401 = @login_redirect;

       auth_request_set $gw_uid  $upstream_http_x_auth_user_id;
       auth_request_set $gw_user $upstream_http_x_auth_user;
       auth_request_set $gw_role $upstream_http_x_auth_role;

       proxy_set_header X-Auth-User-Id   $gw_uid;
       proxy_set_header X-Auth-User      $gw_user;
       proxy_set_header X-Auth-Role      $gw_role;
       proxy_set_header X-Gateway-Secret "${GATEWAY_TRUST_SECRET}";

       client_max_body_size 100m;
       proxy_pass http://${KB_HOST_IP}:8088/;
       proxy_set_header Host $http_host;
       proxy_set_header X-Real-IP $remote_addr;
       proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
       proxy_set_header X-Forwarded-Proto $scheme;
   }
   location = /kb-admin { return 301 /kb-admin/admin; }
   ```

### A.2 Traefik (`ForwardAuth`) + Authelia / Authentik 接入映射示例

若上游使用 Authelia（默认透传 `Remote-User`、`Remote-Groups`），无需改网关，只需在 `general-kb/.env` 调整映射：

```env
AUTH_MODE=gateway
GATEWAY_TRUST_SECRET=<共享防伪密钥>
GATEWAY_HEADER_USER_ID=Remote-User
GATEWAY_HEADER_USERNAME=Remote-User
GATEWAY_HEADER_ROLE=Remote-Groups
GATEWAY_ADMIN_ROLES=admins,kb-admin
```
