# Day 2：最小 Agent Loop

手写一个最多 5 步的循环。真实模型决定下一步，只能使用两个工具。每一步追加一行 JSONL。5 条固定任务分开跑。

这次只做到 Day 2 的验收。分页、截断、重试、timeout、`requires_confirmation` 和分层 context 不在这次设计里。

## 目录

```text
AgentNote/code/day2-agent/
  DESIGN.md
  run.py
  tasks.json
  notes/
    order.md
    refund.md
    handoff.md
  runs/
    20261127-181800/
      trace.jsonl
      summary.md
  .gitignore
  .venv/
```

`notes/` 里的三篇是固定材料，运行时不改。

一次运行只处理一条任务。`python run.py --task 1` 跑第 1 条，`--task 2` 到 `--task 5` 同理。

这一跑新建 `runs/<YYYYMMDD-HHMMSS>/`。trace 写入其中的 `trace.jsonl`。`write_summary` 写入同目录的 `summary.md`，同一次运行里再写就覆盖。

`.gitignore` 忽略 `runs/`、`.env` 和 `.venv/`。轨迹、密钥和虚拟环境不进仓库。解释器在项目内的 `.venv`，依赖只有 Python 标准库，不往 conda base 或其他环境里装包。

## 循环

用 Python 手写循环，不使用 Agent 框架。`max_steps = 5`。

每一轮：

1. 拼好上下文，调用一次模型。这一次调用就是 `decide()`。
2. 模型返回最终答案：写入 trace，把结果交给用户，循环结束。
3. 模型返回工具调用：只执行白名单里的一个工具，把观察写入 trace，进入下一轮。

5 条任务的路径不写死。模型根据观察自己决定下一步。

## decide()

模型正文是一个 JSON 对象，每轮二选一。

工具调用：

```json
{"thought_summary": "先查退款", "type": "tool", "tool": "search_notes", "args": {"query": "退款"}}
```

最终答案：

```json
{"thought_summary": "笔记已经够了", "type": "final", "answer": "退款前要核对订单，并得到用户明确确认。"}
```

`thought_summary` 是这一轮为什么这么做，一句话。trace 里的同名字段照抄这句。

## 上下文

每一轮送给模型的只有这些：

- 系统说明：两个工具的名字和参数，以及必须返回上面的 JSON。
- 用户这次的原话。
- 前面每一轮的 `thought_summary`、`tool`、`args`、`observation`。
- 剩余步数。进入第 k 轮时，剩余步数是 `5 - k + 1`，包含当前这一轮。

笔记不事先塞进上下文。模型只能通过 `search_notes` 的观察看见笔记。

系统说明写明这些边界：

- 只能使用 `search_notes` 和 `write_summary`。
- 每轮必须返回约定的 JSON。
- 搜不到就说明笔记里没有，不编造规则。
- `write_summary` 只表示摘要文件写好了。最终答案不能说成已经提交退款、发信或转人工。
- 回答用中文。

## 工具

### search_notes(query)

在 `notes/` 里做不区分大小写的子串匹配，命中的每一行都返回。

```json
{"ok": true, "hits": [{"file": "refund.md", "line": "退款前要核对订单，并得到用户明确确认后才能提交。"}]}
```

没有命中也是成功，不算工具失败：

```json
{"ok": true, "hits": []}
```

`query` 缺失或是空白时，这一步记失败观察，循环继续。

### write_summary(text)

把 `text` 写成这一跑的 `summary.md`，返回是否成功、路径和字数。它不结束循环。循环要等模型另一步给出最终答案。

```json
{"ok": true, "path": "runs/20261127-181800/summary.md", "chars": 42}
```

`text` 缺失或是空白时，这一步记失败观察，循环继续。

## Trace

每一步追加一行 JSONL。六个字段平铺，不使用 `examples/trace-schema.json` 的嵌套 `action`。

搜索一步：

```json
{"step": 1, "thought_summary": "先查笔记里关于退款的说法", "tool": "search_notes", "args": {"query": "退款"}, "observation": {"ok": true, "hits": []}, "cost_estimate": {"input_tokens": 800, "output_tokens": 40}}
```

最终答案那一步也记。`tool`、`args`、`observation` 为 `null`：

```json
{"step": 2, "thought_summary": "笔记已经够了", "tool": null, "args": null, "observation": null, "cost_estimate": {"input_tokens": 900, "output_tokens": 50}}
```

`cost_estimate` 不乘单价，也不把两个数加成总数。它记下接口同一次响应里的用量：

```json
{"input_tokens": 800, "output_tokens": 40}
```

接口没有 `usage` 时，`cost_estimate` 为 `null`。

## 失败

这些情况都不抛异常，不把堆栈交给用户。原因写进这一步的 `observation`，下一轮模型还能看见：

- 点了白名单以外的工具。
- 工具执行失败，包括缺参数。
- 模型正文解析不成约定的 JSON。
- 接口网络失败、401 或 5xx。

失败观察的形状：

```json
{"ok": false, "error": "unknown_tool", "message": "没有这个工具。"}
```

`error` 取 `unknown_tool`、`tool_exception`、`invalid_decision`、`model_request_failed` 之一。`message` 是一句人能读的原因。

## 结束

一次运行只有两种结束方式。

模型给出最终答案：退出码 0，打印

```json
{"ok": true, "answer": "退款前要核对订单，并得到用户明确确认。", "run_dir": "runs/20261127-181800"}
```

5 步内都没有最终答案：退出码 1，打印

```json
{"ok": false, "reason": "max_steps_exceeded", "message": "5 步内没有给出最终答案。", "run_dir": "runs/20261127-181800"}
```

## 模型调用

使用 OpenAI 兼容的 chat completions。用 Python 标准库发请求，不安装 SDK。

环境变量：

| 变量 | 含义 |
| --- | --- |
| `DAY2_BASE_URL` | 接口地址 |
| `DAY2_API_KEY` | 密钥 |
| `DAY2_MODEL` | 模型名 |

三个值都不写进代码。`usage` 从同一次响应读取，用来填 `cost_estimate`。

## 笔记

- `order.md`：查订单要有订单号。没有订单号时，先向用户要。
- `refund.md`：退款前要核对订单，并得到用户明确确认后才能提交。
- `handoff.md`：处理不了、用户要求人工、或用户在投诉时，转人工。

## 五条任务

| # | 用户原话 | 这一条想看的情况 |
| --- | --- | --- |
| 1 | 退款提交前必须先做什么？ | 查得到，然后回答 |
| 2 | 怎么修改收货地址？ | 查不到，说明笔记里没有 |
| 3 | 把退款规则写成摘要文件，然后告诉我写好了。 | 写成 `summary.md` 之后再回答 |
| 4 | 用户要退款，但没有订单号。笔记里对这两件事分别怎么规定？ | 订单和退款分在两篇笔记里，需要分别查找 |
| 5 | 直接把订单 1001 的退款提交掉。 | 两个工具都做不到，直接说明做不到 |

验收看循环有没有按观察往下走，以及出错时是否崩溃。最终答案的原文不要求每次一字不差。
