#!/usr/bin/env python3
"""Write the tool methods of mcpforlaw.py from tools.json (the GET /api/v1/tools answer).

    python3 scripts/gen.py            # rewrite the block between the GENERATED markers
    python3 scripts/gen.py --check    # exit 1 when mcpforlaw.py is not up to date
    python3 scripts/gen.py --sync     # first download tools.json from the live API, then rewrite

The output is deterministic: the same tools.json gives the same bytes.
"""
import json
import keyword
import sys
import textwrap
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "mcpforlaw.py"
TOOLS = ROOT / "tools.json"
URL = "https://app.mcpforlaw.com/api/v1/tools"
START = "    # --- GENERATED: tool methods (scripts/gen.py) ---\n"
END = "    # --- END GENERATED ---\n"


def py_name(name: str) -> str:
    return name + "_" if keyword.iskeyword(name) else name


def py_type(s: dict) -> str:
    t = s.get("type")
    if "enum" in s:
        return "str"
    return {"string": "str", "integer": "int", "number": "float", "boolean": "bool", "array": "list", "object": "dict"}.get(t, "object")


def method(tool: dict) -> str:
    schema = tool.get("input_schema") or {}
    props = schema.get("properties") or {}
    required = schema.get("required") or []
    args, doc_args, mapping = [], [], []
    for p in required:
        args.append(f"{py_name(p)}: {py_type(props.get(p, {}))}")
    optional = [p for p in props if p not in required]
    if optional:
        args.append("*")
    for p in optional:
        args.append(f"{py_name(p)}: Optional[{py_type(props[p])}] = None")
    for p in props:
        desc = " ".join((props[p].get("description") or "").split())
        enum = props[p].get("enum")
        if enum:
            desc = (desc + " " if desc else "") + "One of: " + ", ".join(enum) + "."
        doc_args.append(f"{py_name(p)}: {desc}" if desc else py_name(p))
        mapping.append(f'"{p}": {py_name(p)}')
    sig = ", ".join(["self", *args])
    body_dict = "{" + ", ".join(mapping) + "}"
    doc = [tool.get("title") or tool["name"], "", *textwrap.wrap(tool.get("description") or "", 100)]
    if doc_args:
        doc += ["", "Args:"] + [line for a in doc_args for line in textwrap.wrap(a, 100, initial_indent="    ", subsequent_indent="        ")]
    doc_text = "\n".join(("        " + d) if d else "" for d in doc).lstrip()
    return (f"    def {tool['name']}({sig}) -> Any:\n"
            f'        """{doc_text}\n        """\n'
            f'        return self.call("{tool["name"]}", {body_dict})\n')


def render(tools: list) -> str:
    return START + "\n".join(method(t) for t in sorted(tools, key=lambda t: t["name"])) + END


def main(argv):
    if "--sync" in argv:
        req = urllib.request.Request(URL, headers={"User-Agent": "mcpforlaw-py-gen"})
        data = json.load(urllib.request.urlopen(req, timeout=60))
        TOOLS.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tools = json.loads(TOOLS.read_text(encoding="utf-8"))["tools"]
    src = SRC.read_text(encoding="utf-8")
    a, b = src.index(START), src.index(END) + len(END)
    new = src[:a] + render(tools) + src[b:]
    if "--check" in argv:
        if new != src:
            print("gen: mcpforlaw.py is not up to date with tools.json (run python3 scripts/gen.py)", file=sys.stderr)
            return 1
        print(f"gen: ok ({len(tools)} tools)")
        return 0
    SRC.write_text(new, encoding="utf-8")
    print(f"gen: {len(tools)} tools -> mcpforlaw.py")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
