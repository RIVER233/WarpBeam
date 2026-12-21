# 存储接口与适配验收

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[查询计划与故障恢复](systems.zh-CN.md) · [English](storage.md) · [接口](../../src/warpbeam/storage.py) · [共用测试](../../tests/test_storage_contract.py)

当前生产实现仅有 SQLite。SourceBackend 定义所有者的资料版本操作。SDK 的写入与撤回已经经过该接口。授权读取、图、复核和向量投影仍有 SQLite 专用事务，暂不支持通过连接串切换数据库。

| 操作 | 一致性要求 |
|---|---|
| apply_bytes | 写入前核对大小和摘要，撤回使用 None。当前版本、段落、词法索引和旧向量失效随同一事务发布。任一环节失败不得推进版本。 |
| status | 以域和文档为键返回最近事件，撤回仍保留版本水位。 |
| search | 同一快照内只查可见的当前版本，命中绑定精确引用，同分顺序稳定。 |
| resolve / read | 核验域、文档、版本、原文摘要和含序号的段落摘要。旧引用不得跳到新版本。 |

同键并发写都要序列化，包括首次插入。旧版本返回 stale，完全相同的写入返回 duplicate，同版不同内容返回 conflict。模型计算不占写锁。发布前重检版本、模型身份及缓存代次。模型返回后再次验权，图关系两端必须可见。

运行 `PYTHONPATH=src python3 -B -m unittest discover -s tests -p test_storage_contract.py`。新适配器继承 SourceContract 和 ReaderContract，提供工厂，每例独立隔离，重开句柄指向同一份测试数据。重用相同用例，并另跑权限、图、证据和向量回归。引用、幂等、错误码严格一致。分词器不同导致的排序差异另用公共基准验收。

SQLite 的回滚日志和 WAL 是同一引擎的两种配置。下一候选为 PostgreSQL。正式支持前须在真实实例验证事务、重启和并发。向量索引始终作为可重建投影。
