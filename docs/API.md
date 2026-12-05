# HTTP 接口

| 方法 | 路径 | 响应 |
| --- | --- | --- |
| GET | /health | 数据库就绪状态与 WAL 模式 |
| GET | /v1/actions | 可执行的业务动作名 |
| POST | /v1/actions/{action} | 执行 JSON 对象并返回 result 及 replayed |
| GET | /v1/audit?limit=25 | 最近已提交动作，limit 可取 1–100 |

POST 请求使用 application/json 和固定 Content-Length，最多 256 KiB。错误返回
`{"error":{"code":"…","message":"…"}}`。400 表示请求格式错误，404 表示路由或动作
不存在，409 表示状态冲突，422 表示业务参数非法，503 表示暂时不可用。

只有明确声明可重放的动作才使用 Idempotency-Key。业务读取始终重新读取状态或权限。
审计接口只返回动作、时间和输入摘要。

## 推荐排法试验

| 动作 | 关键字段 | 说明 |
| --- | --- | --- |
| `start-ranking-trial` | trial_id, market, first_arm, as_of | 开一场试验；同一市场只允许一场 running |
| `stop-ranking-trial` | trial_id, as_of | 停试并冻结胜方；重复调用 `changed=false` |
| `ranking-trial` | trial_id 或 market | 查看轮次、得票、领先方与当前排法 |
| `recommend-kit` | 可选 trial_id | 带 trial_id 时生成试验单，轮流出单 |

试验单候选带 `trial_arm` 与 `trial_shared_top`；确认交接的响应可带 `trial_vote`，说明本次
确认是否计票（重试返回 `changed=false` 且不重复计票）。停试前已发清单回读保持原顺序。
