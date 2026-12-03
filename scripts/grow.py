#!/usr/bin/env python3
"""
grow.py — 丝绸之路知识图谱「自生长引擎」

负责"propose → validate → apply → commit"循环里的确定性部分：
结构校验 + 落盘。不做任何事实推理，因此引擎本身不可能产生幻觉；
事实由生成提案的 LLM 负责，落盘前永远有人工 diff 审阅。

子命令:
  validate             校验当前图（孤儿边 / 重复 id / 同名异人 / 格式）
  frontier [--top N]   列出「生长前沿」：价值高但连接少的冷门人物
  relations            关系词统计（当前图上所有 relation 的频次）
  apply --proposal X   应用一个增长提案（原子写入，先全量预检）

示例:
  python3 scripts/grow.py validate
  python3 scripts/grow.py frontier --top 10
  python3 scripts/grow.py apply --proposal scripts/proposal.json --dry-run
  python3 scripts/grow.py apply --proposal scripts/proposal.json
"""

import argparse
import copy
import datetime
import json
import sys
from collections import Counter

DATA_DEFAULT = "data/silk-road.json"
NODE_CATEGORIES = ["cities", "figures", "goods", "events"]


# ---------- IO ----------
def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(graph, path):
    # 与原始文件保持一致：2 空格缩进、ensure_ascii=False、无结尾换行
    with open(path, "w", encoding="utf-8") as f:
        json.dump(graph, f, ensure_ascii=False, indent=2)


# ---------- 图工具 ----------
def all_nodes(graph):
    for cat in NODE_CATEGORIES:
        for n in graph.get("nodes", {}).get(cat, []):
            yield cat, n


def collect_ids(graph):
    return {n["id"] for _, n in all_nodes(graph)}


def bump_version(v, level="patch"):
    a, b, c = (int(x) for x in v.split("."))
    if level == "major":
        a, b, c = a + 1, 0, 0
    elif level == "minor":
        a, b, c = a, b + 1, 0
    else:
        c += 1
    return f"{a}.{b}.{c}"


# ---------- validate ----------
def validate(graph):
    """返回 (errors, warnings)。errors 是结构硬伤，warnings 是语义提示。"""
    errors, warnings = [], []
    nodes = graph.get("nodes", {})
    id2cat = {}
    name2id = {}

    for cat in NODE_CATEGORIES:
        for n in nodes.get(cat, []):
            nid = n.get("id")
            if not nid:
                errors.append(f"{cat}: 节点缺 id（{n.get('name')}）")
                continue
            if nid in id2cat:
                errors.append(f"id 重复: '{nid}' 同时是 {id2cat[nid]} 和 {cat}")
            id2cat[nid] = cat
            if not n.get("name"):
                errors.append(f"{cat}.{nid}: 缺 name")
            else:
                key = (cat, n["name"])
                if key in name2id and name2id[key] != nid:
                    warnings.append(
                        f"同名异人? {cat} '{n['name']}' 出现两次: {name2id[key]} vs {nid}"
                    )
                name2id[key] = nid
            sig = n.get("significance")
            if sig is not None and (not isinstance(sig, int) or not 1 <= sig <= 5):
                warnings.append(f"{cat}.{nid}: significance 应为 1–5 整数，当前 {sig!r}")

    for i, e in enumerate(graph.get("edges", [])):
        for end in ("source", "target"):
            x = e.get(end)
            if x not in id2cat:
                errors.append(f"edge[{i}]: {end} '{x}' 不是任何节点 id")
        if not e.get("relation"):
            errors.append(f"edge[{i}]: 缺 relation")

    for i, r in enumerate(graph.get("routes", [])):
        for x in r.get("nodes", []):
            if x not in id2cat:
                errors.append(f"route[{i}]: 节点 '{x}' 不存在")
        if r.get("goods_id") and r["goods_id"] not in id2cat:
            errors.append(f"route[{i}]: goods_id '{r['goods_id']}' 不存在")

    return errors, warnings


# ---------- frontier ----------
def frontier(graph, top=10):
    """生长前沿 = 重要度高、但连接还少的冷门人物。"""
    degree = {}
    for e in graph.get("edges", []):
        for end in ("source", "target"):
            degree[e[end]] = degree.get(e[end], 0) + 1

    rows = []
    for f in graph["nodes"].get("figures", []):
        d = degree.get(f["id"], 0)
        sig = f.get("significance", 1)
        score = round(sig / (d + 1), 3)  # 价值 / (连接数+1)
        rows.append((score, d, sig, f["id"], f["name"], f.get("era", "")))
    rows.sort(key=lambda r: (-r[0], -r[2], r[1]))
    return rows[:top]


# ---------- propose ----------
def figure_context(graph, fid):
    """返回 (figure, edges, unconnected, name) 供提案生成参考。"""
    fig = next((f for f in graph["nodes"].get("figures", []) if f["id"] == fid), None)
    if fig is None:
        return None

    neighbors, edges = set(), []
    for e in graph.get("edges", []):
        if e["source"] == fid:
            neighbors.add(e["target"])
            edges.append((e["target"], e["relation"], "→"))
        elif e["target"] == fid:
            neighbors.add(e["source"])
            edges.append((e["source"], e["relation"], "←"))

    def name(x):
        for cat in NODE_CATEGORIES:
            for n in graph["nodes"].get(cat, []):
                if n["id"] == x:
                    return n["name"]
        return x

    unconnected = {}
    for cat in NODE_CATEGORIES:
        cands = []
        for n in graph["nodes"].get(cat, []):
            if n["id"] == fid or n["id"] in neighbors:
                continue
            cands.append((n.get("significance", 0), n["id"], n["name"]))
        if cat in ("cities", "goods"):
            cands = [c for c in cands if c[0] >= 3]  # 城市/物产只保留高价值
        cands.sort(key=lambda c: -c[0])
        unconnected[cat] = cands

    return fig, edges, unconnected, name


# ---------- export-vault ----------
CAT_DIR = {"cities": "城市", "figures": "人物", "goods": "物产", "events": "事件"}
CAT_SINGULAR = {"cities": "city", "figures": "figure", "goods": "goods", "events": "event"}

# 正文「基本信息」的中文标签映射
BODY_LABELS = {
    "figures": [("type", "身份"), ("era", "时代"), ("era_range", "生卒")],
    "cities": [("modern_name", "现代名"), ("country", "国家"), ("era", "时代"), ("role", "角色")],
    "goods": [("category", "类别"), ("origin", "原产地"), ("direction", "方向")],
    "events": [("display_year", "时间"), ("dynasty", "朝代")],
}
# frontmatter 的字段（ASCII 键，便于 Dataview 查询）
FM_KEYS = {
    "cities": ["country", "era", "role", "lat", "lng"],
    "figures": ["era", "era_range"],
    "goods": ["category", "origin", "direction"],
    "events": ["year", "display_year", "dynasty"],
}


def _yaml_val(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_yaml_val(x) for x in v) + "]"
    return '"' + str(v).replace('"', '\\"') + '"'


def _safe_name(name):
    import re
    return re.sub(r'[\\/:*?"<>|]', "_", name)


def export_vault(graph, out_dir):
    import os
    nodes = graph["nodes"]
    id2node = {n["id"]: (cat, n) for cat in NODE_CATEGORIES for n in nodes.get(cat, [])}

    adj = {}
    for e in graph.get("edges", []):
        adj.setdefault(e["source"], []).append((e["target"], e["relation"]))
        adj.setdefault(e["target"], []).append((e["source"], e["relation"]))

    # 分配文件名（跨全库去重，避免同名节点冲突）
    used, filename, conflicts = {}, {}, []
    for cat in NODE_CATEGORIES:
        for n in nodes.get(cat, []):
            base = _safe_name(n["name"])
            if base in used and used[base] != n["id"]:
                base = f"{base}（{CAT_DIR[cat]}）"
                conflicts.append((used.get(base), n["id"]))
            used[base] = n["id"]
            filename[n["id"]] = base

    def render(nid):
        cat, n = id2node[nid]
        L = []
        # frontmatter
        L.append("---")
        L.append(f"type: {CAT_SINGULAR[cat]}")
        L.append(f"id: {_yaml_val(n['id'])}")
        for k in FM_KEYS[cat]:
            if n.get(k) not in (None, "", []):
                L.append(f"{k}: {_yaml_val(n[k])}")
        if n.get("significance") is not None:
            L.append(f"significance: {n['significance']}")
        L.append("---")
        L.append("")
        L.append(f"# {n['name']}")
        L.append("")
        if n.get("description"):
            L.append(f"> {n['description']}")
            L.append("")

        attrs = []
        for k, label in BODY_LABELS[cat]:
            if n.get(k) not in (None, "", []):
                v = "、".join(n[k]) if isinstance(n[k], list) else n[k]
                attrs.append(f"- **{label}**：{v}")
        if attrs:
            L.append("## 基本信息")
            L.extend(attrs)
            L.append("")

        rels = adj.get(nid, [])
        if rels:
            L.append("## 关联")
            L.append("")
            groups = {}
            for other_id, rel in rels:
                ocat = id2node[other_id][0]
                groups.setdefault(CAT_DIR[ocat], []).append((other_id, rel))
            for g in ["人物", "城市", "物产", "事件"]:
                if g in groups:
                    L.append(f"### {g}")
                    for other_id, rel in sorted(groups[g], key=lambda x: x[1]):
                        L.append(f"- [[{filename[other_id]}]] · {rel}")
                    L.append("")
        return "\n".join(L).rstrip() + "\n"

    # 写页面
    for cat in NODE_CATEGORIES:
        d = os.path.join(out_dir, CAT_DIR[cat])
        os.makedirs(d, exist_ok=True)
        for n in nodes.get(cat, []):
            with open(os.path.join(d, filename[n["id"]] + ".md"), "w", encoding="utf-8") as f:
                f.write(render(n["id"]))

    # 总览 MOC
    meta = graph["meta"]
    lines = ["# 丝绸之路知识库", ""]
    lines.append(f"> 自动生成自 data/silk-road.json · v{meta.get('version')} · {meta.get('last_updated')}")
    lines.append("")
    for cat in NODE_CATEGORIES:
        items = sorted(nodes.get(cat, []), key=lambda n: (-n.get("significance", 0), n["name"]))
        links = "　".join(f"[[{filename[n['id']]}]]" for n in items)
        lines.append(f"## {CAT_DIR[cat]}（{len(items)}）")
        lines.append("")
        lines.append(links)
        lines.append("")
    with open(os.path.join(out_dir, "总览.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines).rstrip() + "\n")

    return conflicts


# ---------- apply ----------
def apply(graph, proposal):
    """原子合并提案。任何预检失败都不动图，返回 (errors, warnings, summary)。"""
    errors, warnings, summary = [], [], {}
    add_nodes = proposal.get("add_nodes", {})
    add_edges = proposal.get("add_edges", [])

    for cat in add_nodes:
        if cat not in NODE_CATEGORIES:
            errors.append(f"add_nodes 含未知分类 '{cat}'（应为 {NODE_CATEGORIES}）")

    existing = collect_ids(graph)
    new_ids = set()
    for cat in NODE_CATEGORIES:
        for n in add_nodes.get(cat, []):
            nid = n.get("id")
            if not nid:
                errors.append(f"add_nodes.{cat}: 缺 id")
            elif nid in existing or nid in new_ids:
                errors.append(f"add_nodes.{cat}: id '{nid}' 重复")
            else:
                new_ids.add(nid)
            if not n.get("name"):
                errors.append(f"add_nodes.{cat}.{nid}: 缺 name")
        summary[cat] = len(add_nodes.get(cat, []))

    full_ids = existing | new_ids
    for e in add_edges:
        for end in ("source", "target"):
            if e.get(end) not in full_ids:
                errors.append(f"add_edges: {end} '{e.get(end)}' 不是已知节点")
        if not e.get("relation"):
            errors.append(f"add_edges: 缺 relation（{e}）")
    summary["edges"] = len(add_edges)

    if errors:
        return errors, warnings, summary

    # 全量预检通过后才动图（原子）
    for cat in NODE_CATEGORIES:
        graph["nodes"].setdefault(cat, [])
        graph["nodes"][cat].extend(add_nodes.get(cat, []))
    graph["edges"].extend(add_edges)

    graph["meta"]["version"] = bump_version(graph["meta"].get("version", "0.0.0"))
    graph["meta"]["last_updated"] = datetime.date.today().isoformat()
    return errors, warnings, summary


# ---------- CLI ----------
def main():
    p = argparse.ArgumentParser(description="丝绸之路知识图谱自生长引擎")
    p.add_argument("--data", default=DATA_DEFAULT, help="数据文件路径")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("validate", help="校验当前图")

    fp = sub.add_parser("frontier", help="生长前沿：价值高但连接少的冷门人物")
    fp.add_argument("--top", type=int, default=10)

    sub.add_parser("relations", help="关系词统计")

    pp = sub.add_parser("propose", help="生成某人物的生长卡（供写提案参考）")
    pp.add_argument("--figure", required=True, help="人物 id")

    ev = sub.add_parser("export-vault", help="从 JSON 生成 Obsidian vault（人物页 + 双链）")
    ev.add_argument("--out", default="vault", help="输出目录（默认 vault/）")

    ap = sub.add_parser("apply", help="应用增长提案")
    ap.add_argument("--proposal", required=True, help="提案 JSON 路径")
    ap.add_argument("--dry-run", action="store_true", help="只预检不落盘")

    a = p.parse_args()
    graph = load(a.data)

    if a.cmd == "validate":
        errors, warnings = validate(graph)
        _report("validate", errors, warnings)
        sys.exit(1 if errors else 0)

    elif a.cmd == "frontier":
        print("生长前沿（价值高 · 连接少 · 优先生长）\n")
        print(f"{'score':>6}  {'deg':>4}  {'sig':>4}  {'id':20}  {'name':8}  era")
        for score, d, sig, fid, name, era in frontier(graph, a.top):
            print(f"{score:>6}  {d:>4}  {sig:>4}  {fid:20}  {name:8}  {era}")

    elif a.cmd == "relations":
        c = Counter(e["relation"] for e in graph["edges"])
        print(f"共 {len(c)} 种关系词，{len(graph['edges'])} 条边\n")
        for rel, n in c.most_common():
            print(f"  {n:3d}  {rel}")

    elif a.cmd == "propose":
        res = figure_context(graph, a.figure)
        if res is None:
            print(f"✗ 找不到人物 '{a.figure}'")
            sys.exit(1)
        fig, edges, unconnected, name = res
        print(f"=== 生长卡: {fig['name']} ({fig['id']}) ===")
        print(f"era: {fig.get('era','')} / significance: {fig.get('significance','')}")
        print(f"desc: {fig.get('description','')[:120]}…")
        print(f"\n现有连接 ({len(edges)}):")
        for target, rel, d in edges:
            print(f"  {name(target)}  {d}  {rel}")
        print("\n可挂载的未连接节点（按价值排序）:")
        for cat in NODE_CATEGORIES:
            cands = unconnected[cat]
            if not cands:
                continue
            shown = ", ".join(f"{nm}({sig})" for sig, i, nm in cands[:12])
            tail = f" …共{len(cands)}" if len(cands) > 12 else ""
            print(f"  [{cat}] {shown}{tail}")

    elif a.cmd == "export-vault":
        conflicts = export_vault(graph, a.out)
        for c in conflicts:
            print(f"⚠ 同名节点已重命名: {c}")
        import os
        counts = {CAT_DIR[c]: len(graph["nodes"].get(c, [])) for c in NODE_CATEGORIES}
        print(f"✓ 已生成 Obsidian vault → {a.out}/")
        print(f"  人物{counts['人物']} · 城市{counts['城市']} · 物产{counts['物产']} · 事件{counts['事件']} · 总览 1")
        print("  提示：用 Obsidian 打开该目录即可看到双链图；Git 记录每次变更")

    elif a.cmd == "apply":
        proposal = json.load(open(a.proposal, encoding="utf-8"))
        draft = copy.deepcopy(graph)
        errors, warnings, summary = apply(draft, proposal)
        if errors:
            print("✗ 预检失败，未写入任何内容：")
            for e in errors:
                print(f"  - {e}")
            sys.exit(1)
        for w in warnings:
            print(f"⚠ {w}")
        print("✓ 预检通过，本次增长：")
        for cat in NODE_CATEGORIES:
            if summary.get(cat):
                print(f"  + {summary[cat]} {cat}")
        if summary.get("edges"):
            print(f"  + {summary['edges']} 边")
        print(f"  版本 {graph['meta']['version']} → {draft['meta']['version']}")
        print(f"  上次更新 {graph['meta']['last_updated']} → {draft['meta']['last_updated']}")

        if a.dry_run:
            print("\n(dry-run，未落盘)")
            sys.exit(0)

        save(draft, a.data)
        print(f"\n✓ 已写入 {a.data}")
        print("  提示：git diff 审阅后 commit")


def _report(label, errors, warnings):
    for w in warnings:
        print(f"⚠ {w}")
    if errors:
        print(f"✗ {label}: {len(errors)} 个错误")
        for e in errors:
            print(f"  - {e}")
    else:
        print(f"✓ {label}: 通过" + (f"（{len(warnings)} 个警告）" if warnings else ""))


if __name__ == "__main__":
    main()
