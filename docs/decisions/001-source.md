# 001 · 旧事件晚到时，谁决定哪一版可读？

**状态**　已用于 source/1 的本地输入。检索端、来源认证与多机写入留待后续验证。

## 反例

试验报告 EF-204 从 42 MPa 修订为 46 MPa，随后被撤销。若撤销直接删掉唯一一行，
迟到的第一版就像一份全新的文档。另一个风险是先把版本号改为 2，附件校验却失败，
导致正确的第二版重试时被当作重复事件。

本实现以 (source_id, doc_id) 标识文档。来源端分配递增修订号，摘要用于校验字节。
撤销后保留最新修订和事件，清空正文。若撤销先于正文到达，依然记住该修订。

```mermaid
stateDiagram-v2
    [*] --> Unknown
    Unknown --> Current: upsert r1
    Unknown --> Withdrawn: withdraw r3 arrives first
    Current --> Current: verified upsert r2
    Current --> Withdrawn: withdraw r3
    Withdrawn --> Withdrawn: late r1 or repeated r3
    Withdrawn --> Current: verified upsert r4
```

## 两个有竞争力的方案

| 方案 | 优势 | 代价与重评条件 |
| --- | --- | --- |
| SQLite 一行存版本、事件和字节（采用） | 一次提交即可同时切换三者。重复投递无需原附件 | 读文件与计算摘要占用写锁。当前限制 32 MiB。若写等待时间超过交互预算，先量耗时分布 |
| 内容寻址文件库 + SQLite 指针 | 适合大文件、去重、流式校验和多个工作进程 | 需要先固化文件、再切换指针、最后回收孤儿。出现大附件或重复内容占用明显时优先实验 |

两个方案都可以接消息队列。队列负责运送事件，接收端仍须处理重复和乱序。
当前只处理可信本地清单，先验证单机事务。没有以未实测的吞吐量选择架构。

```mermaid
sequenceDiagram
    participant P as Producer
    participant C as CLI
    participant D as SQLite
    P->>C: source/1 event
    C->>C: Validate closed schema
    C->>D: BEGIN IMMEDIATE and read head
    alt Older or same revision
        D-->>C: stale, duplicate or conflict
    else Newer upsert
        C->>C: Read bounded object and verify SHA-256
        alt Valid
            C->>D: Commit metadata and bytes
        else Invalid
            C->>D: Roll back without advancing revision
        end
    else Newer withdrawal
        C->>D: Commit metadata with NULL payload
    end
    C-->>P: JSON result and exit code
```

## 构建中容易忽略的边界

- 摘要针对原始字节。检出时自动转换换行会让夹具失效，故示例对象在 .gitattributes 中关闭文本转换。
- 本地直接运行测试容易掩盖漏打包。校验脚本从源码包解包构建 wheel，在空虚拟环境安装，离开源码目录重放四次事件和一次晚到事件。示例随源码包分发，运行时 wheel 保持精简。
- 双写测试允许两种合法先后次序，最终状态必须为第三版撤销且正文为空。它验证并发下的结果，不证明所有崩溃时序。
- 若未来接入不可信来源，必须先加入来源认证、授权和防止恶意提高修订号的策略。摘要无法证明事件来自谁。

复现见 [README](../../README.md)。失败用例见 [顺序与并发](../../tests/integration/test_ordering.py) 和 [输入契约](../../tests/unit/test_source.py)。
