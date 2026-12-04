import argparse
import json
import os
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

from tools import run_tool, tool_list_text

ROOT = Path(__file__).resolve().parent
TASKS_PATH = ROOT / "tasks.json"
MAX_STEPS = 5

SYSTEM = """你是客服笔记助手。你只能使用下面列出的工具。

工具列表：
{tools}

每轮只返回一个 JSON 对象，不要使用 Markdown。二选一：

{{"thought_summary": "这一步为什么这样做", "type": "tool", "tool": "search_notes", "args": {{"query": "退款"}}}}
{{"thought_summary": "这一步为什么这样做", "type": "final", "answer": "给用户的中文回答"}}

回答用中文。"""


# 从 .env 读取配置；系统里已有的同名变量不覆盖。
def load_env(path):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        key, value = text.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


# 从接口返回的 usage 取出输入和输出 token 数。
def cost_from_usage(usage):
    if not isinstance(usage, dict):
        return None
    input_tokens = usage.get("input_tokens", usage.get("prompt_tokens"))
    output_tokens = usage.get("output_tokens", usage.get("completion_tokens"))
    if input_tokens is None or output_tokens is None:
        return None
    return {"input_tokens": input_tokens, "output_tokens": output_tokens}


# 拼出这一轮发给模型的系统说明、用户原话、历史观察和剩余步数。
def build_messages(task, history, remaining):
    lines = [f"用户原话：{task}", f"剩余步数：{remaining}"]
    lines.append("前面各轮：")
    if history:
        lines.extend(json.dumps(item, ensure_ascii=False) for item in history)
    else:
        lines.append("无")
    return [
        {"role": "system", "content": SYSTEM.format(tools=tool_list_text())},
        {"role": "user", "content": "\n".join(lines)},
    ]


# 调用一次模型，得到最终答案或工具调用。请求或解析失败时返回失败观察。
def decide(task, history, remaining, config):
    url = config["base_url"].rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    payload = {
        "model": config["model"],
        "messages": build_messages(task, history, remaining),
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {config['api_key']}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = json.loads(response.read().decode("utf-8"))
        content = body["choices"][0]["message"].get("content") or ""
        decision = json.loads(content)
        if not isinstance(decision, dict):
            raise ValueError("模型返回的不是 JSON 对象。")
        cost = cost_from_usage(body.get("usage"))
    except Exception as exc:
        return {
            "type": "error",
            "thought_summary": "",
            "observation": {"ok": False, "error": "model_request_failed", "message": str(exc)},
            "cost": None,
        }

    thought = str(decision.get("thought_summary") or "")
    if decision.get("type") == "final":
        return {"type": "final", "thought_summary": thought, "answer": str(decision.get("answer") or ""), "cost": cost}
    if decision.get("type") == "tool":
        args = decision.get("args")
        return {
            "type": "tool",
            "thought_summary": thought,
            "tool": decision.get("tool"),
            "args": args if isinstance(args, dict) else {},
            "cost": cost,
        }
    return {
        "type": "error",
        "thought_summary": thought,
        "observation": {"ok": False, "error": "invalid_decision", "message": "模型返回的不是约定的 JSON。"},
        "cost": cost,
    }


# 跑一条任务：最多 5 轮，写出 trace，并打印最终结果。
def run_task(task, config):
    run_dir = ROOT / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True)
    trace_path = run_dir / "trace.jsonl"
    summary_path = run_dir / "summary.md"
    relative_run = run_dir.relative_to(ROOT).as_posix()
    history = []

    for step in range(1, MAX_STEPS + 1):
        decision = decide(task, history, MAX_STEPS - step + 1, config)
        thought = decision["thought_summary"]
        cost = decision["cost"]
        tool = None
        args = None
        observation = None

        if decision["type"] == "final" and decision["answer"]:
            record = trace_line(step, thought, None, None, None, cost)
            append_trace(trace_path, record)
            print(json.dumps({"ok": True, "answer": decision["answer"], "run_dir": relative_run}, ensure_ascii=False, indent=2))
            return 0

        if decision["type"] == "tool":
            tool = decision["tool"]
            args = decision["args"]
            observation = run_tool(tool, args, {"summary_path": summary_path})
        else:
            observation = decision["observation"]

        record = trace_line(step, thought, tool, args, observation, cost)
        append_trace(trace_path, record)
        history.append({"thought_summary": thought, "tool": tool, "args": args, "observation": observation})

    print(json.dumps({
        "ok": False,
        "reason": "max_steps_exceeded",
        "message": "5 步内没有给出最终答案。",
        "run_dir": relative_run,
    }, ensure_ascii=False, indent=2))
    return 1


# 组装 trace.jsonl 的一行。
def trace_line(step, thought, tool, args, observation, cost):
    return {
        "step": step,
        "thought_summary": thought,
        "tool": tool,
        "args": args,
        "observation": observation,
        "cost_estimate": cost,
    }


# 把这一轮追加到 trace.jsonl。
def append_trace(trace_path, record):
    with trace_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


# 读取参数和配置，启动指定编号的那一条任务。
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", type=int, required=True, choices=(1, 2, 3, 4, 5))
    args = parser.parse_args()
    load_env(ROOT / ".env")

    missing = [name for name in ("DAY2_BASE_URL", "DAY2_API_KEY", "DAY2_MODEL") if not os.environ.get(name)]
    if missing:
        print(json.dumps({"ok": False, "reason": "missing_env", "message": "缺少环境变量：" + "、".join(missing)}, ensure_ascii=False, indent=2))
        return 1

    tasks = {item["id"]: item["text"] for item in json.loads(TASKS_PATH.read_text(encoding="utf-8"))}
    config = {
        "base_url": os.environ["DAY2_BASE_URL"],
        "api_key": os.environ["DAY2_API_KEY"],
        "model": os.environ["DAY2_MODEL"],
    }
    return run_task(tasks[args.task], config)


if __name__ == "__main__":
    sys.exit(main())
