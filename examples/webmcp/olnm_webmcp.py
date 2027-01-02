#!/usr/bin/env python3
"""🧭 olnmの道具をWebMCPへ登録する試作（stdlibのみ、olnm本番は不変）。

olnm.py のヘルプ行（``# <emoji> name: 説明``）をテキストとして読み、
ブラウザ側で安全に呼べる読み取り専用の道具だけをWebMCPへ登録する
静的ページを生成する。シェル実行・ファイル変更・ネットワークを伴う
one-liner は登録しない。登録できるのは、カタログ検索（ls / grep /
like / sections / show のヘルプ行のみ）と、olnm calc と同じ上限を持つ
有界な算術評価だけである。

登録の形はPSWBの汎用部品 ``pswlib/webmcp.py``（PSWB #949/#950）が
正本である。改訂版 ``window.toolManager.registerTool()`` では説明・
スキーマを ``naturalLanguageProperties`` の下へ入れなければ、登録が
成功してもエージェントに道具が見えない。旧入口
``document.modelContext.registerTool()`` は説明・スキーマを最上位に
置く。本試作のページ内JSはその変換と入口検査（説明・スキーマ欠落、
秘密らしい引数名、同名重複の拒否）を鏡写しする。PSWB部品を直接
取り込める環境では、そちらへ置き換えること。

限界: 実ブラウザでの登録は未確認である。カタログは生成時点の
スナップショットであり、olnm.py の更新後は再生成が必要である。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

__all__ = ["entries", "tool_definitions", "validate_definitions",
           "new_tool_shape", "legacy_tool_shape", "render_html"]

HELP = re.compile(r"^# (\S+) ([A-Za-z_0-9]+): (.*)$")
SECTION = re.compile(r"^# ─+ (\S+) (\S+) ─+$")
_SECRET_WORDS = ("token", "password", "secret", "api_key", "apikey",
                 "authorization")


def entries(olnm_text: str) -> list[dict]:
    """olnm.py のテキストからヘルプ行カタログを読む（実行はしない）。"""
    out, sec = [], "meta"
    for line in olnm_text.splitlines():
        if m := SECTION.match(line):
            sec = m.group(2)
        elif m := HELP.match(line):
            out.append({"section": sec, "emoji": m.group(1),
                        "name": m.group(2), "desc": m.group(3),
                        "net": "🌍" in m.group(3) and "🎛️" not in m.group(3)})
    return out


def _schema(properties: dict, required: list | None = None) -> dict:
    return {"type": "object", "properties": properties,
            "required": required or [], "additionalProperties": False}


_ROW = {"type": "object",
        "properties": {"section": {"type": "string"},
                       "emoji": {"type": "string"},
                       "name": {"type": "string"},
                       "desc": {"type": "string"},
                       "net": {"type": "boolean"}},
        "required": ["section", "emoji", "name", "desc", "net"],
        "additionalProperties": False}


def tool_definitions() -> list[dict]:
    """登録する道具定義。説明には何を返すかと制約を書く。"""
    return [
        {"name": "olnm_ls", "title": "olnm one-liner一覧",
         "description": "olnmのone-linerカタログ行（section、emoji、name、"
                        "desc、net）を返す。section指定で絞り込み、"
                        "offline=trueでネット不要のものだけに絞る。"
                        "読み取り専用で、シェル実行はしない。"
                        "カタログはページ生成時点のスナップショットである。",
         "inputSchema": _schema({
             "section": {"type": "string",
                         "description": "セクション名（例: git）。省略で全件"},
             "offline": {"type": "boolean",
                         "description": "trueでネット不要のものだけ"}}),
         "outputSchema": _schema({"rows": {"type": "array", "items": _ROW}},
                                 ["rows"]),
         "readOnly": True},
        {"name": "olnm_grep", "title": "olnmカタログ検索",
         "description": "olnmのone-liner名と説明を検索し、一致した"
                        "カタログ行を返す。全ての語が一致するものだけを"
                        "返し、大文字小文字は区別しない。読み取り専用で、"
                        "シェル実行はしない。",
         "inputSchema": _schema(
             {"words": {"type": "array", "items": {"type": "string"},
                        "description": "検索語の列（1語以上）"}}, ["words"]),
         "outputSchema": _schema({"rows": {"type": "array", "items": _ROW}},
                                 ["rows"]),
         "readOnly": True},
        {"name": "olnm_like", "title": "olnm近い名前",
         "description": "打ち間違いや断片に近いolnmのone-liner名を返す。"
                        "部分一致を先に、次に類似度の高いものを返す。"
                        "読み取り専用である。",
         "inputSchema": _schema(
             {"word": {"type": "string", "description": "断片または誤記"},
              "limit": {"type": "integer", "minimum": 1, "maximum": 20,
                        "description": "最大件数（既定6）"}}, ["word"]),
         "outputSchema": _schema(
             {"names": {"type": "array", "items": {"type": "string"}}},
             ["names"]),
         "readOnly": True},
        {"name": "olnm_sections", "title": "olnmセクション一覧",
         "description": "olnmカタログのセクション名を出現順に返す。"
                        "読み取り専用である。",
         "inputSchema": _schema({}),
         "outputSchema": _schema(
             {"sections": {"type": "array", "items": {"type": "string"}}},
             ["sections"]),
         "readOnly": True},
        {"name": "olnm_show", "title": "olnmヘルプ行",
         "description": "指定したone-linerのヘルプ行（section、emoji、"
                        "name、desc、net）を返す。シェル定義本体は返さず、"
                        "実行もしない。未知の名前ではrowがnullになる。",
         "inputSchema": _schema(
             {"name": {"type": "string", "description": "one-liner名"}},
             ["name"]),
         "outputSchema": _schema({"row": {"anyOf": [_ROW, {"type": "null"}]}},
                                 ["row"]),
         "readOnly": True},
        {"name": "olnm_calc", "title": "olnm有界算術",
         "description": "有界な算術式を評価して数値を返す。使えるのは数値、"
                        "+ - * / // % **、pi/e/tau、sqrt/sin/cos/tan/log/"
                        "log2/log10/exp/ceil/floor/abs/round/min/maxだけであり、"
                        "文・属性・import・シェル実行は受け付けない。"
                        "式は1000文字まで、指数の絶対値は1000まで、"
                        "結果は有限の実数だけを返す。",
         "inputSchema": _schema(
             {"expression": {"type": "string", "description": "算術式"}},
             ["expression"]),
         "outputSchema": _schema({"value": {"type": "number"}}, ["value"]),
         "readOnly": True},
    ]


def validate_definitions(definitions: list[dict]) -> list[dict]:
    """PSWB部品と同じ入口検査: 説明・スキーマ欠落、秘密引数、重複を拒否。"""
    names = []
    for tool in definitions:
        if not str(tool.get("name", "")).strip():
            raise ValueError("tool name must be non-empty")
        if not str(tool.get("description", "")).strip():
            raise ValueError(f"{tool['name']}: description must be non-empty")
        for key in ("inputSchema", "outputSchema"):
            schema = tool.get(key)
            if not isinstance(schema, dict) or schema.get("type") != "object":
                raise ValueError(f"{tool['name']}: {key} must be object schema")
            if schema.get("additionalProperties") is not False:
                raise ValueError(f"{tool['name']}: {key} must close properties")
        secret = [name for name in tool["inputSchema"]["properties"]
                  if any(w in name.lower() for w in _SECRET_WORDS)]
        if secret:
            raise ValueError(f"{tool['name']}: secret-like inputs {secret}")
        names.append(tool["name"])
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        raise ValueError(f"duplicate tool names: {duplicates}")
    return definitions


def new_tool_shape(tool: dict) -> dict:
    """改訂版向けの形。説明・スキーマはnaturalLanguagePropertiesの下。"""
    nl = {"description": tool["description"], "title": tool["title"],
          "inputSchema": tool["inputSchema"],
          "outputSchema": tool["outputSchema"],
          "annotations": {"readOnlyHint": tool["readOnly"]}}
    return {"name": tool["name"], "naturalLanguageProperties": nl}


def legacy_tool_shape(tool: dict) -> dict:
    """旧入口向けの形。説明・スキーマは最上位。"""
    return {"name": tool["name"], "description": tool["description"],
            "title": tool["title"], "inputSchema": tool["inputSchema"],
            "outputSchema": tool["outputSchema"],
            "annotations": {"readOnlyHint": tool["readOnly"]}}


_JS = r"""
const SECRET_WORDS = ["token", "password", "secret", "api_key", "apikey", "authorization"];
function toolProblem(tool) {
  if (!tool || !String(tool.name ?? "").trim()) return "tool name must be non-empty";
  if (!String(tool.description ?? "").trim()) return "tool description must be non-empty";
  if (!tool.inputSchema || tool.inputSchema.type !== "object") return "inputSchema must be object schema";
  for (const name of Object.keys(tool.inputSchema.properties ?? {})) {
    if (SECRET_WORDS.some((w) => name.toLowerCase().includes(w))) return `secret-like input property: ${name}`;
  }
  return null;
}
function newShape(tool) {
  return {name: tool.name, execute: tool.execute,
    naturalLanguageProperties: {description: tool.description, title: tool.title,
      inputSchema: tool.inputSchema, outputSchema: tool.outputSchema,
      annotations: {readOnlyHint: tool.readOnly}}};
}
function legacyShape(tool) {
  return {name: tool.name, description: tool.description, title: tool.title,
    inputSchema: tool.inputSchema, outputSchema: tool.outputSchema,
    annotations: {readOnlyHint: tool.readOnly}, execute: tool.execute};
}
async function registerTool(tool) {
  const problem = toolProblem(tool);
  if (problem) return {registered: false, host: null, error: problem};
  try {
    if (typeof window !== "undefined" && window.toolManager) {
      await window.toolManager.registerTool(newShape(tool));
      return {registered: true, host: "toolManager"};
    }
    if (typeof document !== "undefined" && document.modelContext) {
      await document.modelContext.registerTool(legacyShape(tool));
      return {registered: true, host: "modelContext"};
    }
  } catch (error) { return {registered: false, host: null, error: String(error)}; }
  return {registered: false, host: null};
}
const rows = CATALOG;
const sectionsOf = () => [...new Set(rows.map((r) => r.section))];
function similarity(a, b) {
  const m = a.length, n = b.length;
  const dp = Array.from({length: m + 1}, (_, i) => [i, ...Array(n).fill(0)]);
  for (let j = 0; j <= n; j++) dp[0][j] = j;
  for (let i = 1; i <= m; i++) for (let j = 1; j <= n; j++) {
    dp[i][j] = Math.min(dp[i-1][j] + 1, dp[i][j-1] + 1,
      dp[i-1][j-1] + (a[i-1] === b[j-1] ? 0 : 1));
  }
  return 1 - dp[m][n] / Math.max(m, n, 1);
}
function calc(expression) {
  const src = String(expression ?? "");
  if (src.length > 1000) throw new Error("expression must be at most 1000 characters");
  const tokens = src.match(/\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|[A-Za-z_][A-Za-z0-9_]*|\*\*|\/\/|[-+*\/%(),]/g) ?? [];
  if (tokens.join("").replace(/\s/g, "") !== src.replace(/\s/g, "")) throw new Error("unsupported characters");
  const consts = {pi: Math.PI, e: Math.E, tau: Math.PI * 2};
  const fns = {sqrt: Math.sqrt, sin: Math.sin, cos: Math.cos, tan: Math.tan,
    log: Math.log, log2: Math.log2, log10: Math.log10, exp: Math.exp,
    ceil: Math.ceil, floor: Math.floor, abs: Math.abs, round: Math.round,
    min: Math.min, max: Math.max};
  let pos = 0;
  const peek = () => tokens[pos];
  const bounded = (v) => {
    if (typeof v !== "number" || !Number.isFinite(v)) throw new Error("result must be finite");
    return v;
  };
  function parseExpr() {
    let v = parseTerm();
    while (peek() === "+" || peek() === "-") { const op = tokens[pos++]; const r = parseTerm(); v = bounded(op === "+" ? v + r : v - r); }
    return v;
  }
  function parseTerm() {
    let v = parsePower();
    while (["*", "/", "//", "%"].includes(peek())) {
      const op = tokens[pos++]; const r = parsePower();
      v = bounded(op === "*" ? v * r : op === "/" ? v / r : op === "//" ? Math.floor(v / r) : v % r);
    }
    return v;
  }
  function parsePower() {
    const base = parseAtom();
    if (peek() === "**") {
      pos++; const exp = parsePower();
      if (Math.abs(exp) > 1000) throw new Error("absolute exponent must be <= 1000");
      return bounded(base ** exp);
    }
    return base;
  }
  function parseAtom() {
    const t = tokens[pos++];
    if (t === undefined) throw new Error("unexpected end");
    if (t === "+" || t === "-") return bounded(t === "-" ? -parseAtom() : parseAtom());
    if (t === "(") { const v = parseExpr(); if (tokens[pos++] !== ")") throw new Error("missing )"); return v; }
    if (/^\d/.test(t)) return bounded(Number(t));
    if (t in consts) return consts[t];
    if (t in fns) {
      if (tokens[pos++] !== "(") throw new Error("missing (");
      const args = [];
      if (peek() !== ")") { args.push(parseExpr()); while (peek() === ",") { pos++; args.push(parseExpr()); } }
      if (tokens[pos++] !== ")") throw new Error("missing )");
      return bounded(fns[t](...args));
    }
    throw new Error(`unsupported name: ${t}`);
  }
  const value = parseExpr();
  if (pos !== tokens.length) throw new Error("trailing tokens");
  return bounded(value);
}
const EXECUTE = {
  olnm_ls: ({section, offline} = {}) => ({rows: rows.filter((r) =>
    (!section || r.section === section) && !(offline && r.net))}),
  olnm_grep: ({words} = {}) => {
    if (!Array.isArray(words) || !words.length) throw new Error("words must be a non-empty array");
    const ws = words.map((w) => String(w).toLowerCase());
    return {rows: rows.filter((r) => ws.every((w) => `${r.name} ${r.desc}`.toLowerCase().includes(w)))};
  },
  olnm_like: ({word, limit = 6} = {}) => {
    const w = String(word ?? "").toLowerCase();
    const names = rows.map((r) => r.name);
    const hits = names.filter((n) => n.toLowerCase().includes(w) && n.toLowerCase() !== w);
    const near = names.filter((n) => !hits.includes(n))
      .map((n) => [similarity(w, n.toLowerCase()), n])
      .filter(([s]) => s >= 0.5).sort((a, b) => b[0] - a[0]).map(([, n]) => n);
    return {names: [...hits, ...near].slice(0, Math.min(Math.max(limit, 1), 20))};
  },
  olnm_sections: () => ({sections: sectionsOf()}),
  olnm_show: ({name} = {}) => ({row: rows.find((r) => r.name === name) ?? null}),
  olnm_calc: ({expression} = {}) => ({value: calc(expression)}),
};
const results = [];
const seen = new Set();
for (const def of DEFINITIONS) {
  if (seen.has(def.name)) { results.push({registered: false, host: null, error: `duplicate tool name: ${def.name}`}); continue; }
  seen.add(def.name);
  results.push({name: def.name, ...await registerTool({...def, execute: EXECUTE[def.name]})});
}
document.querySelector("#status").textContent =
  results.map((r) => `${r.name}: ${r.registered ? `registered via ${r.host}` : "not registered"}`).join("\n");
"""


def render_html(catalog: list[dict]) -> str:
    """登録ページを生成する。入口が無い環境では状態表示だけが残る。"""
    definitions = validate_definitions(tool_definitions())
    payload = ("const CATALOG = " + json.dumps(catalog, ensure_ascii=False)
               + ";\nconst DEFINITIONS = "
               + json.dumps(definitions, ensure_ascii=False) + ";\n")
    items = "".join(f"<li><code>{d['name']}</code> {d['title']}</li>"
                    for d in definitions)
    return ("<!DOCTYPE html>\n<html lang=\"ja\"><head><meta charset=\"utf-8\">"
            "<title>olnm WebMCP試作</title></head><body>"
            "<h1>olnm WebMCP試作</h1>"
            f"<p>カタログ{len(catalog)}件、道具{len(definitions)}件。"
            "実ブラウザでの登録は未確認である。</p>"
            f"<ul>{items}</ul><pre id=\"status\">registering…</pre>"
            "<script type=\"module\">" + payload + _JS + "</script>"
            "</body></html>\n")


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    catalog = entries((root / "olnm.py").read_text(encoding="utf-8"))
    out = Path(__file__).resolve().parent / "index.html"
    out.write_text(render_html(catalog), encoding="utf-8")
    print(f"{out}: catalog {len(catalog)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
