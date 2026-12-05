# 共享工具活动套件操作演示

在新数据库中运行 `python3 -m service --db state/demo.sqlite3 demo`。输出包含逐步的动作名和结构化结果。下表按顺序列出动作与每步预期响应。

| 步骤 | 动作 | 预期响应字段 |
| --- | --- | --- |
| 1 | `publish-kit` | revision, changed |
| 2 | `publish-kit` | revision |
| 3 | `publish-event-needs` | revision, status |
| 4 | `recommend-kit` | item_ids, exclusions |
| 5 | `preview-packing` | substitutions |
| 6 | `hold-checkout` | error |
| 7 | `hold-checkout` | state, request_revision, item_revision |
| 8 | `publish-kit` | error |
| 9 | `confirm-checkout` | state, item_id |
| 10 | `report-return` | changed, item_revision |
| 11 | `kit-performance` | samples, codes |
| 12 | `decision-drift` | request_changed, stale_items, expired |
| 13 | `set-kit-status` | status, revision |
| 14 | `recommend-kit` | item_ids, exclusions |
| 15 | `recommend-kit` | error |
| 16–17 | `publish-kit` | revision, changed |
| 18 | `publish-event-needs` | revision, status |
| 19 | `start-ranking-trial` | status, first_arm, changed |
| 20 | `recommend-kit`（带 `trial_id`） | item_ids（先总分后低押金） |
| 21 | `hold-checkout` | state, item_revision |
| 22 | `stop-ranking-trial` | status, changed |
| 23 | `ranking-trial` | votes, policy, winner（停试时领先方） |
| 24 | `confirm-checkout` | state |
| 25 | `ranking-trial` | votes（领走的一方得票） |
| 26 | `recommend-kit`（停试后） | item_ids（按得票领先方排） |
