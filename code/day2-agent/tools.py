import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NOTES_DIR = ROOT / "notes"


# 在固定笔记里按关键词查找命中的行。
def search_notes(args, context):
    query = str(args.get("query", ""))
    needle = query.strip().casefold()
    hits = []
    if needle:
        for path in sorted(NOTES_DIR.glob("*.md")):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line and needle in line.casefold():
                    hits.append({"file": path.name, "line": line})
    return {"ok": True, "hits": hits}


# 把摘要写入这一跑的 summary.md。
def write_summary(args, context):
    text = str(args.get("text", ""))
    summary_path = context["summary_path"]
    summary_path.write_text(text, encoding="utf-8")
    return {
        "ok": True,
        "path": summary_path.relative_to(ROOT).as_posix(),
        "chars": len(text),
    }


TOOLS = [
    {
        "name": "search_notes",
        "description": "在固定笔记里按不区分大小写的子串查找，返回命中的行。查不到就说明笔记里没有，不要编造规则。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "要查找的文字"},
            },
            "required": ["query"],
        },
        "run": search_notes,
    },
    {
        "name": "write_summary",
        "description": "把摘要写成文件。这只表示摘要文件写好了，不表示已经提交退款、发信或转人工。",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要写入的摘要"},
            },
            "required": ["text"],
        },
        "run": write_summary,
    },
]


# 给模型看的工具列表，不包含执行函数。
def tool_specs():
    return [
        {
            "name": tool["name"],
            "description": tool["description"],
            "parameters": tool["parameters"],
        }
        for tool in TOOLS
    ]


# 按名称执行工具。未知工具或执行失败时返回失败观察。
def run_tool(name, args, context):
    tool = next((item for item in TOOLS if item["name"] == name), None)
    if tool is None:
        return {"ok": False, "error": "unknown_tool", "message": f"没有这个工具：{name}"}
    try:
        return tool["run"](args, context)
    except OSError as exc:
        return {"ok": False, "error": "tool_exception", "message": str(exc)}


def tool_list_text():
    return json.dumps(tool_specs(), ensure_ascii=False, indent=2)
